"""Checking and proposing the candidate opportunities of an ``evo-intake/2`` result."""

from __future__ import annotations

from datetime import date

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import intakes, opportunities
from evo_agents.hub.server import opportunity_evidence as lines_of
from evo_agents.hub.server.intake import repository
from evo_agents.hub.server.intake.models import MAX_SUMMARY_CHARS
from evo_agents.hub.server.opportunities import service as project_opportunities
from evo_agents.hub.server.opportunities.models import ProjectOpportunityWrite
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.security import Principal

OPTIONAL = ("window_until", "window_note", "answers")


class Candidate:
    def __init__(self, at: int, raw: dict, lines: list[lines_of.OpportunityEvidenceWrite], held):
        self.at, self.raw, self.lines, self.held = at, raw, lines, held
        self.code: str | None = None

    @property
    def new(self) -> bool:
        return self.held is None


def _sets(raw: dict) -> dict:
    out = {name: raw[name] for name in opportunities.TEXTS}
    out.update({name: raw[name] for name in OPTIONAL if raw.get(name)})
    return out


async def checked(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    document: dict,
    members: dict[str, int],
    reasons: list[str],
) -> list[Candidate]:
    out: list[Candidate] = []
    for at, raw in enumerate(document.get("opportunities") or [], start=1):
        name = f"opportunity {at}"
        lines: list[lines_of.OpportunityEvidenceWrite] = []
        for place, item in enumerate(raw["evidence"], start=1):
            try:
                lines.append(lines_of.OpportunityEvidenceWrite.model_validate(item))
            except ValidationError as exc:
                reasons.extend(f"{name} evidence {place}: {e['msg']}" for e in exc.errors())
        ref = raw.get("matches")
        held = None
        if ref is not None:
            held = await project_opportunities.found(conn, access.project_id, ref)
            if held is None:
                reasons.append(f"{name}: project {access.name} has no opportunity {ref}")
                continue
            given = [f for f in (*opportunities.TEXTS, *OPTIONAL) if f in raw]
            if given:
                reasons.append(
                    f"{name}: it matches {ref}, so it adds lines of evidence only: leave out {', '.join(given)}"
                )
        else:
            reasons.extend(await _new(conn, user, access, raw, lines, members, name))
        if len(lines) != len(raw["evidence"]):
            continue
        reasons.extend(f"{name}: {why}" for why in await lines_of.wrong_lines(conn, held.id if held else None, lines))
        login = raw.get("confirmed_by")
        if login is not None and login not in members:
            reasons.append(f"{name}: confirmed_by {login} holds no grant on the project")
        out.append(Candidate(at, raw, lines, held))
    return out


async def _new(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    raw: dict,
    lines: list[lines_of.OpportunityEvidenceWrite],
    members: dict[str, int],
    name: str,
) -> list[str]:
    wrong: list[str] = []
    missing = [f for f in opportunities.TEXTS if not raw.get(f)]
    if missing:
        wrong.append(f"{name}: a new opportunity says {', '.join(missing)}")
    basis = raw.get("basis") or {}
    unbased = [f for f in opportunities.TEXTS if f not in basis]
    if unbased:
        wrong.append(f"{name}: say where {', '.join(unbased)} come from: a quote of a source, or inferred")
    given = [f for f in ("window_until", "window_note") if raw.get(f) and f not in basis]
    if given:
        wrong.append(f"{name}: say where {', '.join(given)} come from: a quote of a source, or inferred")
    if raw.get("window_until"):
        try:
            date.fromisoformat(raw["window_until"])
        except ValueError:
            wrong.append(f"{name}: window_until {raw['window_until']} is not a calendar date")
    if missing:
        return wrong
    signals = {line.signal for line in lines}
    confirmed = raw.get("confirmed_by") in members
    if not confirmed:
        if not (signals & set(intakes.DEMAND_SIGNALS)) and not raw.get("answers"):
            wrong.append(
                f"{name}: no demand: add a line of signal {', '.join(intakes.DEMAND_SIGNALS)}, or name the problems "
                "it answers (answers), or have a member of the project confirm it (confirmed_by)"
            )
        if not signals & set(intakes.LEVERAGE_SIGNALS):
            wrong.append(
                f"{name}: no leverage: add a line of signal {' or '.join(intakes.LEVERAGE_SIGNALS)}, or have a "
                "member of the project confirm it (confirmed_by)"
            )
    if raw.get("window_until") and "window" not in signals:
        wrong.append(f"{name}: window_until {raw['window_until']} needs a line of signal window")
    if wrong:
        return wrong
    try:
        body = ProjectOpportunityWrite.model_validate(_sets(raw))
    except ValidationError as exc:
        return [f"{name} {'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
    return [f"{name}: {why}" for why in (await project_opportunities.values(conn, user, access, body, None))[1]]


def _summary(intake: str, candidate: Candidate) -> str:
    if candidate.new:
        inferred = [f for f in opportunities.TEXTS if candidate.raw["basis"][f] == "inferred"]
        tail = f" (inferred: {', '.join(inferred)})" if inferred else ""
        text = (
            f"Intake {intake}: a new opportunity{tail}, from {len(candidate.lines)} lines: {candidate.raw['statement']}"
        )
    else:
        text = f"Intake {intake}: {len(candidate.lines)} lines of evidence for {candidate.raw['matches']}"
    return " ".join(text.split())[:MAX_SUMMARY_CHARS]


async def propose(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, intake: str, candidates: list[Candidate]
) -> list[dict]:
    code = await project_opportunities.next_code(conn, access.project_id)
    number = opportunities.number_of(code) or 1
    made: list[dict] = []
    for candidate in candidates:
        lines = [line.model_dump() for line in candidate.lines]
        if candidate.new:
            candidate.code = opportunities.code(number)
            number += 1
            sets, version, kind = _sets(candidate.raw), 0, "new_opportunity"
        else:
            candidate.code = opportunities.code(candidate.held.number)
            sets, version, kind = {}, candidate.held.revision, "evidence"
        values = {
            "project_id": access.project_id,
            "kind": "opportunity",
            "target": {"opportunity": candidate.code},
            "change": {"set": sets, "unset": [], "evidence": lines},
            "summary": _summary(intake, candidate),
            "base_version": version,
            "proposed_by": user.user_id,
        }
        proposal_id = await repository.propose(conn, values)
        made.append(
            {
                "candidate": candidate.at,
                "kind": kind,
                "opportunity": candidate.code,
                "proposal_id": proposal_id,
                "lines": len(lines),
            }
        )
    return made
