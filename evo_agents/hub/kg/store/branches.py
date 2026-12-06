"""Draft branches of a project's graph (plan kg-centralized-on-hub, criterion a5): a writer or a run's agent opens one
from main, applies operations to it (``evo_agents.kg.branch_ops``) while main does not change, reads it, its
structural diff and the ontology rules it breaks (``evo_agents.kg.ontology_rules``), then merges it into main or drops
it. The routes are ``evo_agents.hub.server.kg.routes.branches``, the CLI ``evo-agents hub kg branch``.

A branch is a row of kg_branches (its name, the build of main it was opened at, its status) and its operations in
kg_branch_ops, in order. It keeps no copy of main's rows: its graph is main's as the tables hold it now with its
operations applied. Each operation records the rows of main it reads (``before``) when it is applied.

An apply, a diff, a check and a merge read only the rows of main the branch's operations reach
(``kg_branch_scope``), not the whole graph: the rest is the same on main and on the branch.

A merge runs in one transaction under the project's advisory lock (``BranchStore.lock``, which a build that writes main's
graph takes as well, ``kg_build.keep_graph``): it is refused with 409 when a row an operation read on main is no
longer what it read (main moved under it), or when the branch adds a violation of a hard rule (``HARD``) main does
not have. Otherwise main's tables take the rows the branch changed (``GraphStore.write_changes``), a reader is
notified as after a build and reads only those, and the branch's
operations stay as a layer of main: each later build applies the operations of the merged branches, in the order
they merged, to what it built (``BranchStore.overlay``), so a merge outlives the next build. Dropping a branch deletes it and its
operations; a merged branch cannot be dropped."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from dataclasses import dataclass

from sqlalchemy import BigInteger, delete, func, insert, literal, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.kg.store import branch_scope as kg_branch_scope
from evo_agents.hub.kg.store.rows import MAIN, GraphStore
from evo_agents.hub.tables import core as tables
from evo_agents.kg import branch_ops, ontology_rules
from evo_agents.kg.snapshot.core import Snapshot, StoreRows

log = logging.getLogger(__name__)

NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
RESERVED = ("main",)
MERGED_OP = "merged"  # the marker a merge appends to a branch's operations: its id orders the merged branches
HARD = ("wrong_endpoint", "cardinality", "cycle", "duplicate_key")  # rules a merge may not break anew
LOCK_BASE = 0x6B67_0000_0000  # "kg" then the project id: the advisory lock of the writes to a project's main graph


class BranchError(Exception):
    def __init__(self, status: int, message: str, detail: dict | None = None):
        super().__init__(message)
        self.status = status
        self.detail = detail or {}


@dataclass(frozen=True)
class Branch:
    id: int
    name: str
    status: str
    base_build_id: int | None
    created_by: int | None
    created_at: str
    ops: int

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


Reader = tuple[frozenset[str], tuple[int, int] | None]  # a reader's audience and its ceiling (level, location)


def _ops_count():
    ops = tables.kg_branch_ops
    return (
        select(func.count())
        .where(ops.c.branch_id == tables.kg_branches.c.id, ops.c.op != MERGED_OP)
        .scalar_subquery()
        .label("ops")
    )


def _branch(row) -> Branch:
    m = row._mapping
    return Branch(
        m["id"], m["name"], m["status"], m["base_build_id"], m["created_by"], m["created_at"].isoformat(), m["ops"]
    )


def _plain(op: dict) -> dict:
    return {k: v for k, v in op.items() if k != "before"}


def _replayed(op: dict) -> dict:
    plain = _plain(op)
    if plain.get("op") == "node.put" and (op.get("before") or {}).get(plain.get("id")) is not None:
        plain["update"] = True
    return plain


def _json_rows(found: dict[str, tuple | None]) -> dict[str, list | None]:
    return {key: None if row is None else list(row) for key, row in found.items()}


def _applied(rows: StoreRows, ops: list[dict]) -> StoreRows:
    try:
        return branch_ops.apply(rows, [_plain(op) for op in ops])
    except branch_ops.OpError as exc:
        raise BranchError(422, str(exc)) from None


def _seen(main: StoreRows, rows: StoreRows, reader: Reader | None) -> set[str] | None:
    if reader is None:
        return None
    every = {r[0] for r in (*main.nodes, *main.edges, *rows.nodes, *rows.edges)}
    hidden = set()
    for side in (main, rows):
        hidden |= {r[0] for r in (*side.nodes, *side.edges)} - branch_ops.visible(side, *reader)
    return every - hidden


def violations(main: StoreRows, rows: StoreRows, rules: ontology_rules.Rules) -> dict:
    if not rules:
        return {"rules": False, "violations": [], "new": [], "hard": []}
    on_branch = ontology_rules.check(Snapshot.from_stored(rows), rules)
    on_main = {(v.rule, v.key) for v in ontology_rules.check(Snapshot.from_stored(main), rules)}
    shown = [dataclasses.asdict(v) for v in on_branch]
    new = [s for s, v in zip(shown, on_branch, strict=True) if (v.rule, v.key) not in on_main]
    return {"rules": True, "violations": shown, "new": new, "hard": [v for v in new if v["rule"] in HARD]}


def _shown(violation: dict, seen: set[str]) -> bool:
    return all(i in seen for i in (*violation["nodes"], *violation["edges"]))


def _conflicts(main: StoreRows, ops: list[dict]) -> list[dict]:
    out = []
    for i, op in enumerate(ops):
        before = op.get("before") or {}
        now = _json_rows(branch_ops.rows_of(main, *branch_ops.touched(_plain(op))))
        out += [{"op": i, "id": key} for key in sorted(now) if before.get(key) != now[key]]
    return out


def merged_hash(content_hash: str, groups: list[list[dict]]) -> str:
    for ops in groups:
        content_hash = branch_ops.ops_hash(content_hash, [_plain(op) for op in ops])
    return content_hash


def _overlaid(rows: StoreRows, groups: list[list[dict]], skipped: list[str]) -> StoreRows:
    for ops in groups:
        rows = branch_ops.apply(rows, [_replayed(op) for op in ops], skipped, [_plain(op) for op in ops])
    return rows


@dataclass(frozen=True)
class BranchStore:
    conn: AsyncConnection
    project_id: int

    async def lock(self) -> None:
        await self.conn.execute(select(func.pg_advisory_xact_lock(literal(LOCK_BASE, BigInteger) + self.project_id)))

    async def branches(self, status: str | None = None) -> list[Branch]:
        b = tables.kg_branches
        query = select(b, _ops_count()).where(b.c.project_id == self.project_id).order_by(b.c.id.desc())
        if status is not None:
            query = query.where(b.c.status == status)
        return [_branch(row) for row in await self.conn.execute(query)]

    async def get(self, name: str) -> Branch:
        b = tables.kg_branches
        query = select(b, _ops_count()).where(b.c.project_id == self.project_id, b.c.name == name)
        row = (await self.conn.execute(query)).first()
        if row is None:
            raise BranchError(404, f"the project has no graph branch named {name!r}")
        return _branch(row)

    async def _main_build(self) -> int | None:
        heads = tables.kg_graph_heads
        return await self.conn.scalar(
            select(heads.c.build_id).where(heads.c.project_id == self.project_id, heads.c.branch_id == MAIN)
        )

    async def _has_main(self) -> bool:
        heads = tables.kg_graph_heads
        found = await self.conn.scalar(
            select(heads.c.project_id).where(heads.c.project_id == self.project_id, heads.c.branch_id == MAIN)
        )
        return found is not None

    async def create(self, name: str, user_id: int | None) -> Branch:
        if not NAME.fullmatch(name or "") or name in RESERVED:
            raise BranchError(
                422,
                f"a branch name is 1 to 63 of a-z, 0-9, '.', '_', '-', starting with a letter or digit, not {RESERVED[0]}",
            )
        if not await self._has_main():
            raise BranchError(409, "the project has no graph on the hub yet: a branch opens from main once it is built")
        b = tables.kg_branches
        if (
            await self.conn.scalar(select(b.c.id).where(b.c.project_id == self.project_id, b.c.name == name))
            is not None
        ):
            raise BranchError(409, f"the project has a graph branch named {name!r} already")
        base = await self._main_build()
        await self.conn.execute(
            insert(b).values(project_id=self.project_id, name=name, base_build_id=base, created_by=user_id)
        )
        return await self.get(name)

    async def _ops(self, branch_id: int) -> list[dict]:
        o = tables.kg_branch_ops
        rows = await self.conn.execute(
            select(o.c.payload).where(o.c.branch_id == branch_id, o.c.op != MERGED_OP).order_by(o.c.id)
        )
        return [row.payload for row in rows]

    async def _open(self, name: str) -> Branch:
        branch = await self.get(name)
        if branch.status != "open":
            raise BranchError(409, f"graph branch {name!r} is {branch.status}, not open")
        return branch

    async def apply(self, name: str, ops: list, user_id: int | None, writer: Reader) -> dict:
        await self.lock()
        branch = await self._open(name)
        if not isinstance(ops, list) or not ops or len(ops) > branch_ops.MAX_OPS:
            raise BranchError(422, f"apply takes a list of 1 to {branch_ops.MAX_OPS} operations")
        try:
            fresh = [branch_ops.normalize(op) for op in ops]
        except branch_ops.OpError as exc:
            raise BranchError(422, str(exc)) from None
        kept = await self._ops(branch.id)
        main = (await self._reach([*kept, *fresh])).rows
        before = _applied(main, kept)
        branch_rows = _applied(before, fresh)
        touched = {key for op in fresh for ids in branch_ops.touched(op) for key in ids}
        touched |= branch_ops.changed_ids(before, branch_rows)  # a merge moves edges, a delete takes them away
        refused = branch_ops.write_refusal(before, branch_rows, touched, *writer)
        if refused:
            raise BranchError(403, refused)
        values = []
        for op in fresh:
            node_ids, edge_ids = branch_ops.touched(op)
            before = _json_rows(branch_ops.rows_of(main, node_ids, edge_ids))
            values.append(
                {"branch_id": branch.id, "op": op["op"], "payload": {**op, "before": before}, "by_user": user_id}
            )
        await self.conn.execute(insert(tables.kg_branch_ops), values)
        nodes, edges = await kg_branch_scope.totals(self.conn, self.project_id)
        return {
            "branch": name,
            "applied": len(fresh),
            "ops": len(kept) + len(fresh),
            "nodes": nodes + len(branch_rows.nodes) - len(main.nodes),
            "edges": edges + len(branch_rows.edges) - len(main.edges),
        }

    async def _reach(self, ops: list[dict], rules: ontology_rules.Rules | None = None) -> kg_branch_scope.Reach:
        found = await kg_branch_scope.reach(self.conn, self.project_id, ops, rules)
        if found is None:
            raise BranchError(409, "the project has no graph on the hub yet")
        return found

    async def _scoped(
        self, name: str, rules: ontology_rules.Rules | None = None
    ) -> tuple[Branch, StoreRows, StoreRows, list[dict]]:
        branch = await self.get(name)
        ops = await self._ops(branch.id) if branch.status == "open" else []
        main = (await self._reach(ops, rules)).rows
        return branch, main, _applied(main, ops) if ops else main, ops

    async def changes(self, name: str) -> tuple[StoreRows, StoreRows]:
        _, main, rows, _ = await self._scoped(name)
        return main, rows

    async def diff(self, name: str, reader: Reader | None = None) -> dict:
        branch, main, rows, _ = await self._scoped(name)
        found = branch_ops.diff(main, rows)
        seen = _seen(main, rows, reader)
        return {"branch": branch.as_dict(), **(found if seen is None else branch_ops.shown_diff(found, seen))}

    async def _rules(self) -> ontology_rules.Rules:
        configs = tables.kg_configs
        ontology = await self.conn.scalar(select(configs.c.ontology).where(configs.c.project_id == self.project_id))
        return ontology_rules.rules_of(ontology if isinstance(ontology, dict) else None)

    async def check(self, name: str, reader: Reader | None = None) -> dict:
        rules = await self._rules()
        branch, main, rows, ops = await self._scoped(name, rules)
        found = await asyncio.to_thread(violations, main, rows, rules)
        conflicts = _conflicts(main, ops) if branch.status == "open" else []
        mergeable = not found["hard"] and not conflicts and branch.status == "open"
        seen = _seen(main, rows, reader)
        if seen is not None:
            found = {k: v if k == "rules" else [x for x in v if _shown(x, seen)] for k, v in found.items()}
            conflicts = [c for c in conflicts if c["id"] in seen]
        return {"branch": branch.as_dict(), **found, "conflicts": conflicts, "mergeable": mergeable}

    async def merge(self, name: str, user_id: int | None) -> dict:
        await self.lock()
        branch = await self._open(name)
        ops = await self._ops(branch.id)
        rules = await self._rules()
        reach = await self._reach(ops, rules)
        main = reach.rows
        conflicts = _conflicts(main, ops)
        if conflicts:
            raise BranchError(
                409,
                f"main changed what graph branch {name!r} changes: open a new branch from main",
                {"conflicts": conflicts},
            )
        rows = _applied(main, ops)
        found = await asyncio.to_thread(violations, main, rows, rules)
        if found["hard"]:
            raise BranchError(409, f"graph branch {name!r} breaks a hard ontology rule", {"hard": found["hard"]})
        build_id = await self._main_build()
        changed = await GraphStore(self.conn, self.project_id).write_changes(build_id, main, rows, reach.text)
        b = tables.kg_branches
        await self.conn.execute(update(b).where(b.c.id == branch.id).values(status="merged"))
        marker = {"branch_id": branch.id, "op": MERGED_OP, "payload": {"build_id": build_id}, "by_user": user_id}
        await self.conn.execute(insert(tables.kg_branch_ops).values(**marker))
        return {
            "branch": name,
            "merged": True,
            "ops": len(ops),
            "build_id": build_id,
            "content_hash": rows.content_hash,
            "changed": changed,
            **branch_ops.diff(main, rows)["counts"],
        }

    async def drop(self, name: str) -> dict:
        await self.lock()
        branch = await self.get(name)
        if branch.status == "merged":
            raise BranchError(409, f"graph branch {name!r} is merged: its operations are a layer of main")
        await self.conn.execute(delete(tables.kg_branches).where(tables.kg_branches.c.id == branch.id))
        return {"branch": name, "dropped": True, "ops": branch.ops}

    async def merged(self) -> list[list[dict]]:
        b, o = tables.kg_branches, tables.kg_branch_ops
        merged_at = select(o.c.branch_id, o.c.id.label("at")).where(o.c.op == MERGED_OP).subquery()
        query = (
            select(o.c.branch_id, o.c.payload)
            .join(b, b.c.id == o.c.branch_id)
            .join(merged_at, merged_at.c.branch_id == b.c.id)
            .where(b.c.project_id == self.project_id, b.c.status == "merged", o.c.op != MERGED_OP)
            .order_by(merged_at.c.at, o.c.id)
        )
        groups: dict[int, list[dict]] = {}
        for row in await self.conn.execute(query):
            groups.setdefault(row.branch_id, []).append(row.payload)
        return list(groups.values())

    async def overlay(self, rows: StoreRows, groups: list[list[dict]]) -> StoreRows:
        if not groups:
            return rows
        skipped: list[str] = []
        out = await asyncio.to_thread(_overlaid, rows, groups, skipped)
        if skipped:
            log.warning(
                "merged graph branch operations no longer apply",
                extra={"project_id": self.project_id, "why": skipped[:5], "skipped": len(skipped)},
            )
        return out
