"""The settle chat of a version: where members settle with @ba the findings of level decide its review left open."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chats, features
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.chats.models.access import ChatAccess
from evo_agents.hub.server.chats.models.views import person_author
from evo_agents.hub.server.chats.repository.access import projects_by_id
from evo_agents.hub.server.chats.repository.store import add_member, member_event
from evo_agents.hub.server.chats.service.access import chat_access, uncleared
from evo_agents.hub.server.chats.service.members import label_now, put_agent, put_person
from evo_agents.hub.server.chats.service.notices import notice_added
from evo_agents.hub.server.chats.service.posting import insert_message
from evo_agents.hub.server.hub_admin.service import settings as hub_settings
from evo_agents.hub.server.identity.service.user_emails import logins_of_emails
from evo_agents.hub.server.profile_store import Profile, by_id
from evo_agents.hub.server.security import MACHINE, Principal
from evo_agents.hub.server.srs.models.doc import SrsError
from evo_agents.hub.server.srs.repository import revisions, store
from evo_agents.hub.server.srs.repository import settle as rows
from evo_agents.hub.server.srs.repository.settle import SettleVersion
from evo_agents.hub.server.srs.repository.store import Settings
from evo_agents.hub.server.srs.service import findings, notices
from evo_agents.hub.server.srs.service.use_case_reviews import owners_of
from evo_agents.hub.tables.areas.srs import KG_NODE_KINDS

log = logging.getLogger(__name__)

HUB = "the hub"
SETTLED = "Đã chốt"
GIST_CHARS = 200
_PLAN_NODE = re.compile(r"^plan:([^/]+)(?:/step:.+)?$")
_ITEM_NODE = re.compile(rf"^({'|'.join(sorted({kind.lower() for kind in KG_NODE_KINDS.values()}))}):(.+)$")


@dataclass(frozen=True)
class Opened:
    chat_id: int
    root_id: int
    link: str
    agent_run_id: int | None


async def tell_reviewers(conn: AsyncConnection, project_id: int, review_run_id: int) -> None:
    version = await rows.reviewed_version(conn, project_id, review_run_id)
    if version is None:
        reviewed = await revisions.reviewed_by(conn, review_run_id)
        doc = await store.document_by_id(conn, project_id, reviewed.document_id) if reviewed else None
        if reviewed is not None and doc is not None and doc.latest_version is not None:
            latest = await store.version(conn, doc, doc.latest_version)
            await notices.tell_case_reviewers(conn, project_id, doc, latest, reviewed.key)
        return
    if version.state != "in_review" or version.archived:
        return
    doc = await store.document_by_id(conn, project_id, version.document_id)
    if doc is not None:
        await notices.tell_reviewers(conn, project_id, doc, await store.version(conn, doc, version.number))


def _opened(row) -> Opened | None:
    if row is None:
        return None
    return Opened(row.chat_id, row.root_message_id, chats.chat_link(row.chat_id, row.root_message_id), row.agent_run_id)


async def opened(conn: AsyncConnection, document_id: int) -> Opened | None:
    return _opened(await rows.settle_chat(conn, document_id))


async def _agent(conn: AsyncConnection, project_id: int) -> tuple[Profile | None, int | None]:
    row = await rows.ba_type(conn, project_id)
    return (None, None) if row is None else (await by_id(conn, row.profile_id), row.run_as)


async def _chats_on(conn: AsyncConnection) -> bool:
    instance, _ = await hub_settings.feature_values(conn)
    return features.enabled(features.BY_ID["chats"], instance)


async def _settings(conn: AsyncConnection, version: SettleVersion) -> Settings | None:
    try:
        return await store.project_settings(conn, version.project_id, version.project)
    except SrsError:
        return None


def _owners(settings: Settings | None, code: str | None) -> tuple[str, ...]:
    return owners_of(settings, code) if settings is not None else ()


def _in_chat(link: str | None, chat_id: int) -> bool:
    return bool(link) and (link == chats.chat_link(chat_id) or link.startswith(f"{chats.chat_link(chat_id)}?"))


async def open_chat(conn: AsyncConnection, project_id: int, review_run_id: int) -> Opened | None:
    version = await rows.reviewed_version(conn, project_id, review_run_id)
    if version is None:
        return None
    await rows.lock_document(conn, version.document_id)
    row = await rows.settle_chat(conn, version.document_id)
    found = _opened(row)
    if version.state != "in_review" or version.archived or not await _chats_on(conn):
        return found
    settings = await _settings(conn, version)
    if settings is not None and not settings.wait_for_ba:
        return found
    deciding = await rows.deciding(conn, version.document_id, findings.DECIDE)
    profile, run_as = await _agent(conn, project_id)
    if not deciding or profile is None:
        return found
    live = found if found is not None and any(_in_chat(one.chat_link, found.chat_id) for one in deciding) else None
    fresh = [one for one in deciding if live is None or not _in_chat(one.chat_link, live.chat_id)]
    if not fresh:
        return live
    chat = await _reopened(conn, row, live)
    if chat is None:
        live = None
        fresh = deciding
        creator = await _creator(conn, profile, [version.author_id, run_as])
        if creator is None:
            log.warning("srs settle chat not opened: no member to open it", extra={"version_id": version.id})
            return None
        chat = await _make(conn, version, profile, creator)
    else:
        creator = await _principal(conn, chat.user_id)
    invited, left = await _invite(conn, chat, creator, await _invited(conn, version, fresh, settings))
    above = await rows.use_cases_of(conn, fresh)
    body = _message(version, profile.handle, fresh, above, settings, (invited, left), again=live is not None)
    message_id, _ = await insert_message(conn, chat, body, thread_root_id=None)
    link = chats.chat_link(chat.chat_id, message_id)
    await rows.link_findings(conn, [one.id for one in fresh], link)
    if live is not None:
        log.info("srs settle chat told", extra={"version_id": version.id, "chat_id": chat.chat_id})
        return Opened(chat.chat_id, message_id, link, None)
    values = {"version_id": version.id, "chat_id": chat.chat_id, "root_message_id": message_id}
    await rows.insert_settle_chat(conn, values | {"review_run_id": version.review_run_id, "agent_run_id": None})
    log.info("srs settle chat opened", extra={"version_id": version.id, "chat_id": chat.chat_id})
    return Opened(chat.chat_id, message_id, link, None)


async def _reopened(conn: AsyncConnection, row, live: Opened | None) -> ChatAccess | None:
    if live is None or row is None:
        return None
    try:
        return await chat_access(conn, await _principal(conn, row.created_by), live.chat_id, lock=True)
    except (HTTPException, LookupError):
        return None


async def _principal(conn: AsyncConnection, user_id: int) -> Principal:
    login = await rows.login(conn, user_id)
    if login is None:
        raise LookupError(f"no user {user_id}")
    return Principal(user_id, login, False, None, MACHINE, "")


async def _creator(conn: AsyncConnection, profile: Profile, candidates: list[int | None]) -> Principal | None:
    projects = await projects_by_id(conn, [profile.project_id])
    for user_id in dict.fromkeys(found for found in candidates if found is not None):
        person = await _principal(conn, user_id)
        if person.login.lower() != profile.handle and not await uncleared(conn, {user_id: person.login}, projects):
            return person
    return None


async def _make(conn: AsyncConnection, version: SettleVersion, profile: Profile, creator: Principal) -> ChatAccess:
    title = f"Conflicts of {version.slug}"[: chats.MAX_TITLE_CHARS]
    values = {"title": title, "created_by": creator.user_id, "kind": chats.SETTLE, "direct_profile_id": profile.id}
    chat_id = await rows.insert_chat(conn, values)
    await add_member(conn, chat_id, user_id=creator.user_id, added_by=creator.user_id)
    await member_event(conn, chat_id, "member_added", person_author(creator.login), creator.login)
    chat = await chat_access(conn, creator, chat_id, lock=True)
    await put_agent(conn, creator, chat, profile)
    chat = await label_now(conn, chat)
    await notice_added(conn, replace(chat, login=HUB), creator.user_id)
    target = f"chat:{chat_id} settle {version.slug} v{version.number} agent:@{profile.handle}"
    await audit.record(
        conn,
        actor_id=creator.user_id,
        token_id=None,
        action=audit.CHAT_CREATE,
        target=target,
        project_id=version.project_id,
    )
    return chat


@dataclass
class _Invitees:
    logins: dict[str, str]
    emails: dict[str, str]

    def add(self, login: str | None, why: str) -> None:
        if login and login.lower() not in {name.lower() for name in self.logins}:
            self.logins[login] = why


async def _invited(
    conn: AsyncConnection, version: SettleVersion, deciding: list, settings: Settings | None
) -> _Invitees:
    found = _Invitees({}, {})
    found.add(await _login(conn, version.author_id), f"the author of version {version.number}")
    roles = settings.roles if settings is not None else {}
    for role in ("ba", "qa", "dev"):
        for login in roles.get(role) or []:
            found.add(login, f"role {role}")
    above = await rows.use_cases_of(conn, deciding)
    items = {row.item_id for row in deciding if row.item_id} | {case.id for case in above.values()}
    for row in deciding:
        for login in _owners(settings, _code(row, above)):
            found.add(login, f"an owner of {_code(row, above)}")
        for source in row.sources:
            items |= await _source_people(conn, version, source, found)
        emails = [email for email in row.commit_authors or [] if isinstance(email, str)]
        for email, login in (await logins_of_emails(conn, emails)).items():
            why = f"an author of the newest commits of a file finding #{row.id} names"
            if login is None:
                found.emails.setdefault(email, why)
            else:
                found.add(login, why)
    for login, code in await rows.assignees(conn, items):
        found.add(login, f"assigned a task of {code}")
    return found


def _code(row, above: dict[int, rows.UseCase]) -> str | None:
    case = above.get(row.id)
    return case.code if case is not None and case.code else row.item_code


async def _login(conn: AsyncConnection, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    return await rows.login(conn, user_id)


async def _source_people(conn: AsyncConnection, version: SettleVersion, source: dict, found: _Invitees) -> set[int]:
    kind, ref = source.get("kind"), str(source.get("ref") or "")
    plan = _PLAN_NODE.match(ref) if kind == "node" else None
    if plan is not None:
        found.add(
            await rows.plan_author(conn, version.project_id, plan.group(1)), f"the author of plan {plan.group(1)}"
        )
        return set()
    item = _ITEM_NODE.match(ref) if kind == "node" else None
    code = ref if kind == "code" else item.group(2) if item is not None else None
    if code is None:
        return set()
    held = await rows.holder(conn, version.project_id, code)
    if held is None:
        return set()
    found.add(held.login, f"the author of version {held.number} of {held.slug}, which holds {code}")
    return {held.item_id}


async def _invite(
    conn: AsyncConnection, chat: ChatAccess, creator: Principal, named: _Invitees
) -> tuple[list[str], list[str]]:
    invited, left = [], []
    by_hub = replace(chat, login=HUB)
    for login in named.logins:
        row = await rows.user_by_login(conn, login)
        if row is not None and row.id == creator.user_id:
            continue
        if row is None:
            left.append(f"{login} (no account on this hub)")
            continue
        problems = await uncleared(conn, {row.id: row.login}, chat.projects)
        if problems:
            left.append(f"{row.login} ({problems[0].removeprefix(f'{row.login} (').removesuffix(')')})")
            continue
        try:
            added = await put_person(conn, creator, by_hub, row.id, row.login)
        except HTTPException as exc:
            left.append(f"{row.login} ({exc.detail})")
            continue
        if added:
            invited.append(row.login)
    if named.emails:
        left.append(f"{len(named.emails)} commit author(s) that no member of this hub lists")
    return invited, left


def _gist(text: str) -> str:
    flat = " ".join(text.split())
    end = flat.find(". ")
    first = flat if end < 0 else flat[: end + 1]
    if len(first) <= GIST_CHARS:
        return first
    cut = flat.rfind(" ", 0, GIST_CHARS)
    return flat[: cut if cut > 0 else GIST_CHARS].rstrip(",;:") + " ..."


def _message(
    version: SettleVersion,
    handle: str,
    deciding: list,
    above: dict[int, rows.UseCase],
    settings: Settings | None,
    people: tuple[list[str], list[str]],
    *,
    again: bool,
) -> str:
    invited, left = people
    more = " more" if again else ""
    lines = [
        f"@{handle} reviewed version {version.number} of {version.slug} ({version.title}): {len(deciding)}{more} "
        f"conflict(s) to decide. No version of {version.slug} is approved while one is open.",
        "",
    ]
    for row in deciding:
        case = above.get(row.id)
        about = _code(row, above) or row.item or "the whole document"
        path = (
            store.case_path(version.project, version.slug, version.number, case.key)
            if case is not None
            else store.document_path(version.project, version.slug)
        )
        owners = _owners(settings, _code(row, above))
        who = f" Decides: {', '.join(owners)}." if owners else ""
        lines.append(f"- #{row.id} {about}: {_gist(row.summary)} [Choose]({store.web_url(path)}){who}")
    lines.append("")
    if invited:
        lines.append("Invited: " + ", ".join(invited) + ".")
    if left:
        lines.append("Not invited: " + "; ".join(left) + ".")
    lines.append(
        f"Choose on the use case's page, or write your choice here and @{handle} records it with a line "
        f'"{SETTLED}: ...". An objection within {findings.REOPEN_HOURS} hours of that line opens the finding again.'
    )
    return runs.clip("\n".join(lines), chats.MAX_MESSAGE_BYTES - 200)


__all__ = ["SETTLED", "Opened", "open_chat", "opened", "tell_reviewers"]
