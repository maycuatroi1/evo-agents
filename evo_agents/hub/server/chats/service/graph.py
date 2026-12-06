"""The messages of the hub's group chats as the items of a project's knowledge graph."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chat_runs as rules
from evo_agents.hub import chat_secrets
from evo_agents.hub.plugin.calls import effective_grant, enabled_in
from evo_agents.hub.server.chats.models.access import LabelProject
from evo_agents.hub.server.chats.repository.access import projects_named
from evo_agents.hub.server.chats.repository.graph import messages_of
from evo_agents.kg.ids import utc_text

READS = "chats:read"
CHAT, THREAD, MESSAGE = "chat", "thread", "message"
NAME_TIME = "%Y-%m-%dT%H:%M:%SZ"


def _project_of(part) -> str | None:
    named = part.get("projects") if isinstance(part, dict) else None
    return named[0] if isinstance(named, list) and len(named) == 1 and isinstance(named[0], str) else None


def message_label(label, chat_id: int, project: str, ladders: dict[str, LabelProject]) -> dict | None:
    own, audience = None, {f"chat:{chat_id}"}
    for part in label if isinstance(label, list) else [None]:
        name = _project_of(part)
        if name is None or name not in ladders:
            return None
        if name == project:
            own = part
            continue
        levels = ladders[name].levels
        audience.add(f"grant:{name}:{part.get('level') if part.get('level') in levels else levels[-1]}")
    if own is None:
        return None
    found = {key: own[key] for key in ("level", "location", "integrity") if own.get(key) is not None}
    return {**found, "projects": [project], "audience": sorted(audience)}


def _rank(names: list[str], name) -> int:
    return names.index(name) if name in names else len(names) - 1


def join(labels: list[dict], project: LabelProject) -> dict:
    level = max((label.get("level") for label in labels), key=lambda name: _rank(project.levels, name))
    found = {"level": level, "integrity": "T" if all(label.get("integrity") == "T" for label in labels) else "U"}
    located = [label["location"] for label in labels if label.get("location") is not None]
    if located:
        found["location"] = max(located, key=lambda name: _rank(project.locations, name))
    audience = sorted({principal for label in labels for principal in label["audience"]})
    return {**found, "projects": [project.name], "audience": audience}


def _author(row) -> tuple[str, str]:
    if row.login is not None:
        return "person", row.login
    if row.handle is not None:
        return "agent", f"@{row.handle}"
    if row.guest_name is not None:
        return "guest", rules.guest(row.guest_name)
    return "hub", "hub"


def message_item(source: str, row, label: dict) -> dict:
    kind, author = _author(row)
    root = row.thread_root_id or row.id
    props = {
        "chat": row.chat_id,
        "thread": root,
        "seq": row.seq,
        "author_kind": kind,
        "author": author,
        "sent_at": utc_text(row.created_at),
    }
    if kind == "agent" and row.run_id is not None:
        props["run"] = row.run_id
    item = {
        "id": f"{source}:{MESSAGE}:{row.id}",
        "kind": MESSAGE,
        "title": f"#{row.id} {author} {row.created_at.astimezone(UTC).strftime(NAME_TIME)}",
        "parent": f"{source}:{THREAD}:{row.chat_id}/{root}",
        "rev_time": utc_text(row.created_at),
        "props": props,
        "label": label,
    }
    if row.body.strip():
        item["body"] = {"format": "markdown", "text": chat_secrets.kept_text(row.body, {})}
    return item


def _group_item(source: str, kind: str, key: str, title: str, props: dict, members: list[tuple], rules) -> dict:
    return {
        "id": f"{source}:{kind}:{key}",
        "kind": kind,
        "title": title,
        "rev_time": max(utc_text(row.created_at) for row, _ in members),
        "props": props,
        "label": join([label for _, label in members], rules),
    }


async def read(conn: AsyncConnection, plugin: str, source: str, project_id: int, project: str) -> dict:
    empty = {"items": [], "identifiers": []}
    enabled = await enabled_in(conn, plugin, project_id)
    if enabled is None or READS not in effective_grant(enabled):
        return empty
    rows = await messages_of(conn, project)
    names = {_project_of(part) for row in rows if isinstance(row.label, list) for part in row.label}
    ladders = await projects_named(conn, {name for name in names if name is not None} | {project})
    if project not in ladders:
        return empty
    threads: dict[tuple[int, int], list[tuple]] = defaultdict(list)
    chats: dict[int, list[tuple]] = defaultdict(list)
    items, newest = [], None
    for row in rows:
        label = message_label(row.label, row.chat_id, project, ladders)
        if label is None:
            continue
        items.append(message_item(source, row, label))
        threads[(row.chat_id, row.thread_root_id or row.id)].append((row, label))
        chats[row.chat_id].append((row, label))
        newest = row
    if newest is None:
        return empty
    rules = ladders[project]
    for (chat_id, root), members in threads.items():
        title = f"{members[0][0].title} (thread {root})"
        item = _group_item(source, THREAD, f"{chat_id}/{root}", title, {"chat": chat_id, "root": root}, members, rules)
        items.append({**item, "parent": f"{source}:{CHAT}:{chat_id}"})
    for chat_id, members in chats.items():
        items.append(_group_item(source, CHAT, str(chat_id), members[0][0].title, {"chat": chat_id}, members, rules))
    cursor = {"item": f"{source}:{MESSAGE}:{newest.id}", "at": utc_text(newest.created_at)}
    return {"items": items, "identifiers": [], "cursor": cursor}


__all__ = ["READS", "join", "message_item", "message_label", "read"]
