"""The conflicts @ba finds in a document, and the gate a version's or a use case's approval goes through."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs.core import ACTIVE_STATES
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.srs import BA
from evo_agents.hub.server.srs.models.doc import Document, SrsError
from evo_agents.hub.server.srs.models.template import code_key
from evo_agents.hub.server.srs.repository import findings as repo
from evo_agents.hub.server.srs.repository import store
from evo_agents.hub.server.srs.repository.findings import OPEN, FindingRow
from evo_agents.hub.server.srs.repository.store import DocumentRow, VersionRow
from evo_agents.hub.tables.areas.srs import (
    FINDING_KINDS,
    FINDING_LEVELS,
    MAX_CHAT_LINK_CHARS,
    MAX_COMMIT_AUTHORS,
    MAX_SOURCE_CHARS,
    MAX_SOURCES,
    SOURCE_KINDS,
)

RESOLVED, WAIVED = "resolved", "waived"
DECIDE = "decide"
REOPEN_HOURS = 24
MIN_OPTIONS, MAX_OPTIONS, MAX_OPTION_CHARS = 2, 4, 300
OPTION_KEYS = "ABCD"
SHOWS = ("node", "code", "path")
LINK = re.compile(r"^(https?://|/)\S+$")
ACTIONS = {
    "record": (("kind", "level", "summary", "sources"), ("version", "item", "options")),
    "resolve": (("finding", "resolution"), ("settled_by", "chat_link", "sources")),
    "waive": (("finding", "resolution"), ("settled_by", "chat_link")),
    "reopen": (("finding",), ()),
}


@dataclass(frozen=True)
class Source:
    kind: str
    ref: str
    note: str | None = None

    def as_json(self) -> dict:
        return {"kind": self.kind, "ref": self.ref, **({"note": self.note} if self.note else {})}

    def __str__(self) -> str:
        return f"{self.kind} {self.ref}"


async def findings(conn: AsyncConnection, doc: DocumentRow, status: str | None = None) -> list[FindingRow]:
    return await repo.findings(conn, doc, status)


async def code_documents(
    conn: AsyncConnection, access: ProjectAccess, sink: str | None, rows: list[FindingRow]
) -> dict[str, str]:
    named = [source for row in rows for source in (*row.sources, *row.resolution_sources)]
    keys = sorted({code_key(source["ref"]) for source in named if source.get("kind") == "code"})
    through = store.sink_of(access, sink)
    if not keys or through is None:
        return {}
    held = await repo.code_holders(conn, access.project_id, keys)
    return {key: slug for key, slug, label in held if access.visible(label, through)}


async def finding(conn: AsyncConnection, doc: DocumentRow, finding_id: int) -> FindingRow:
    return await repo.finding(conn, doc, finding_id)


def checked_args(action: str, args: dict) -> None:
    required, allowed = ACTIONS[action]
    missing = [name for name in required if args.get(name) in (None, "", [])]
    if missing:
        raise SrsError(422, f"srs__finding {action} needs {', '.join(missing)}; nothing was written")
    extra = sorted(set(args) - {"action", "document", *required, *allowed})
    if extra:
        raise SrsError(422, f"srs__finding {action} takes no {', '.join(extra)}; nothing was written")


def use_case_of(doc: Document) -> dict[str, str]:
    found = {}
    for index, item in enumerate(doc.items):
        for at in (index, *doc.ancestors(index)):
            above = doc.items[at]
            if above.kind == "use_case" and above.key and item.key:
                found[item.key] = above.key
                break
    return found


def checked_options(raw) -> list[str]:
    options = [str(option).strip() for option in raw or ()]
    if not options:
        return []
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS or len(set(options)) != len(options):
        raise SrsError(422, f"a finding offers {MIN_OPTIONS} to {MAX_OPTIONS} distinct choices, or none")
    if any(not option or len(option) > MAX_OPTION_CHARS for option in options):
        raise SrsError(422, f"each choice of a finding is one sentence of at most {MAX_OPTION_CHARS} characters")
    return options


def chosen(row: FindingRow, option: int | None, note: str) -> str:
    note = note.strip()
    if row.options:
        if option is None or not 0 <= option < len(row.options):
            keys = ", ".join(OPTION_KEYS[: len(row.options)])
            raise SrsError(422, f"finding {row.id} is settled by picking one of its choices: {keys}")
        picked = f"{OPTION_KEYS[option]}. {row.options[option]}"
        return f"{picked}\n\n{note}" if note else picked
    if option is not None:
        raise SrsError(422, f"finding {row.id} offers no choice: say how it is settled in a note")
    if not note:
        raise SrsError(422, f"finding {row.id} offers no choice: say how it is settled in a note")
    return note


def sources_of(raw: list[dict] | None, *, settling: bool = False) -> list[Source]:
    kinds = SOURCE_KINDS if settling else SHOWS
    found: dict[tuple[str, str], Source] = {}
    for entry in raw or []:
        kind, ref = entry.get("kind"), str(entry.get("ref") or "").strip()
        if kind not in kinds:
            what = "settles" if settling else "shows"
            raise SrsError(422, f"a source that {what} a finding is one of {', '.join(kinds)}, not {kind}")
        if not ref or len(ref) > MAX_SOURCE_CHARS:
            raise SrsError(422, f"a source's ref is 1 to {MAX_SOURCE_CHARS} characters")
        found.setdefault((kind, ref), Source(kind, ref, (entry.get("note") or "").strip() or None))
    if len(found) > MAX_SOURCES:
        raise SrsError(422, f"a finding names at most {MAX_SOURCES} sources")
    return list(found.values())


def chat_link(link: str | None) -> str | None:
    if link is None:
        return None
    if len(link) > MAX_CHAT_LINK_CHARS or not LINK.match(link):
        raise SrsError(422, f"chat_link is a path of the hub's web or an http(s) URL of {MAX_CHAT_LINK_CHARS} chars")
    return link


async def looked_up(project: str, sources: list[Source], graph_refs) -> tuple[list[str], tuple[str, ...]]:
    ids = [source.ref for source in sources if source.kind == "node"]
    paths = [source.ref for source in sources if source.kind == "path"]
    if not ids and not paths:
        return [], ()
    if graph_refs is None:
        return [
            f"node ids and paths are looked up only by a tool on the hub's /mcp; {project}'s graph is not read here"
        ], ()
    refs = await graph_refs(ids, paths)
    if refs.why:
        return [f"node ids and paths are looked up in the knowledge graph of project {project}, and {refs.why}"], ()
    where = f"the knowledge graph of project {project} as the run reads it"
    problems = [f"no node of {where} has id {ref}" for ref in refs.ids] + [
        f"no File or Document node of {where} carries path {ref}" for ref in refs.paths
    ]
    return problems, tuple(refs.authors)[:MAX_COMMIT_AUTHORS]


async def graph_problems(project: str, sources: list[Source], graph_refs) -> list[str]:
    return (await looked_up(project, sources, graph_refs))[0]


async def held_problems(
    conn: AsyncConnection, access: ProjectAccess, doc: DocumentRow, found_on: int, sources: list[Source]
) -> list[str]:
    problems = []
    codes = {code_key(source.ref): source.ref for source in sources if source.kind == "code"}
    if codes:
        held = await repo.held_code_keys(conn, access.project_id, list(codes))
        problems += [
            f"no item of project {access.name} holds code {code}" for key, code in codes.items() if key not in held
        ]
    for source in sources:
        if source.kind == "version" and not (
            source.ref.isdigit() and found_on < int(source.ref) <= (doc.latest_version or 0)
        ):
            problems.append(f"{doc.slug} has no version {source.ref} after version {found_on}, which the finding is on")
    return problems


def refused(problems: list[str]) -> SrsError:
    return SrsError(422, f"a source cannot be looked up, so nothing was written: {problems[0]}", detail=problems)


@dataclass(frozen=True)
class NewFinding:
    kind: str
    level: str
    summary: str
    sources: list[Source]
    version: int | None = None
    item: str | None = None
    options: tuple[str, ...] = ()


async def record(
    conn: AsyncConnection,
    access: ProjectAccess,
    doc: DocumentRow,
    new: NewFinding,
    run_id: int | None,
    commit_authors: tuple[str, ...] = (),
) -> FindingRow:
    if new.kind not in FINDING_KINDS or new.level not in FINDING_LEVELS:
        raise SrsError(
            422, f"a finding's kind is one of {', '.join(FINDING_KINDS)}, its level one of {', '.join(FINDING_LEVELS)}"
        )
    if not new.sources:
        raise SrsError(422, "a finding names at least one source that shows it: without one it is no conflict")
    options = checked_options(new.options)
    row = await store.version(conn, doc, new.version)
    problems = await held_problems(conn, access, doc, row.number, new.sources)
    if problems:
        raise refused(problems)
    item_id = await store.item_id(conn, access, doc, new.item) if new.item else None
    values = {
        "document_id": doc.id,
        "version_id": row.id,
        "item_id": item_id,
        "kind": new.kind,
        "level": new.level,
        "sources": [source.as_json() for source in new.sources],
        "summary": new.summary,
        "run_id": run_id,
        "label": doc.label,
        "commit_authors": list(dict.fromkeys(commit_authors))[:MAX_COMMIT_AUTHORS],
        "options": options,
    }
    return await finding(conn, doc, await repo.insert_finding(conn, values))


@dataclass(frozen=True)
class Settling:
    status: str
    resolution: str
    settled_by: int | None = None
    sources: list[Source] = field(default_factory=list)
    chat_link: str | None = None


async def settle(
    conn: AsyncConnection, access: ProjectAccess, doc: DocumentRow, finding_id: int, settling: Settling
) -> FindingRow:
    held = await finding(conn, doc, finding_id)
    if held.status != OPEN:
        raise SrsError(409, f"finding {finding_id} of {doc.slug} is {held.status}: only an open finding is settled")
    if settling.status == RESOLVED and settling.settled_by is None and not settling.sources:
        raise SrsError(
            422,
            "a finding no member settled is settled from the graph: name the sources that settle it (a node, a code, "
            "a path, or a later version of the document), or the member who settled it",
        )
    problems = await held_problems(conn, access, doc, held.version, settling.sources)
    if problems:
        raise refused(problems)
    values = {
        "status": settling.status,
        "resolution": settling.resolution,
        "resolution_sources": [source.as_json() for source in settling.sources],
        "settled_by": settling.settled_by,
    }
    if settling.chat_link is not None:
        values["chat_link"] = settling.chat_link
    await repo.settle(conn, finding_id, values)
    return await finding(conn, doc, finding_id)


async def reopen(conn: AsyncConnection, doc: DocumentRow, finding_id: int) -> FindingRow:
    held = await finding(conn, doc, finding_id)
    if held.status == OPEN:
        raise SrsError(409, f"finding {finding_id} of {doc.slug} is open already")
    if not await repo.reopen(conn, finding_id, REOPEN_HOURS):
        raise SrsError(
            409,
            f"finding {finding_id} of {doc.slug} was {held.status} more than {REOPEN_HOURS} hours ago and is not "
            "reopened: record a new finding with the sources that show the conflict",
        )
    return await finding(conn, doc, finding_id)


def _named(row: FindingRow) -> str:
    about = f", {row.item_code or row.item}" if row.item else ""
    chat = f", chat {row.chat_link}" if row.chat_link else ""
    return f"#{row.id} ({row.kind}{about}{chat})"


async def review_run(conn: AsyncConnection, held: VersionRow):
    return await repo.version_review_run(conn, held.id)


@dataclass(frozen=True)
class Case:
    key: str
    name: str
    content: Document
    review_run_id: int | None = None


async def holds(conn: AsyncConnection, doc: DocumentRow, held: VersionRow, case: Case | None = None):
    deciding = [row for row in await findings(conn, doc, OPEN) if row.level == DECIDE]
    run = await repo.version_review_run(conn, held.id)
    run = run if run is not None and run.state in ACTIVE_STATES else None
    if case is None:
        return deciding, run
    under = use_case_of(case.content)
    deciding = [row for row in deciding if row.item is None or under.get(row.item) == case.key]
    own = await repo.run(conn, case.review_run_id)
    return deciding, run or (own if own is not None and own.state in ACTIVE_STATES else None)


async def approval_hold(
    conn: AsyncConnection, access: ProjectAccess, doc: DocumentRow, held: VersionRow, case: Case | None = None
) -> None:
    deciding, run = await holds(conn, doc, held, case)
    what = f"{case.name} of version {held.number} of {doc.slug}" if case else f"version {held.number} of {doc.slug}"
    if deciding:
        waive = f"evo-agents hub srs waive {doc.slug} FINDING --project {access.name} --reason TEXT"
        raise SrsError(
            409,
            f"{what} is not approved while {len(deciding)} finding(s) of level decide "
            f"are open: {', '.join(_named(row) for row in deciding)}. Settle each in its chat, or an admin of the "
            f"project waives one with `{waive}`",
            detail=[
                {"finding": row.id, "kind": row.kind, "summary": row.summary, "chat_link": row.chat_link}
                for row in deciding
            ],
        )
    if run is not None:
        raise SrsError(
            409,
            f"{what} is not approved while @{BA}'s review {'' if case else f'of its round {held.round} '}"
            f"(run #{run.id}) is {run.state}: approve it once the run ends; a run that failed or was cancelled holds "
            "nothing",
        )


async def held_now(conn: AsyncConnection, doc: DocumentRow, held: VersionRow) -> bool:
    deciding, run = await holds(conn, doc, held)
    return bool(deciding) or run is not None


__all__ = [
    "ACTIONS",
    "DECIDE",
    "Case",
    "OPEN",
    "REOPEN_HOURS",
    "RESOLVED",
    "WAIVED",
    "NewFinding",
    "Settling",
    "Source",
    "approval_hold",
    "chat_link",
    "checked_args",
    "checked_options",
    "chosen",
    "use_case_of",
    "code_documents",
    "finding",
    "findings",
    "graph_problems",
    "held_now",
    "held_problems",
    "holds",
    "looked_up",
    "record",
    "refused",
    "reopen",
    "review_run",
    "settle",
    "sources_of",
]
