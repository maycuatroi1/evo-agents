"""Relays the entities step of a hub build to Claude Code: the build keeps its requests as a blob, and a run of the
project's agent pool posts the answers the next build reads."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.blobs import gc as blob_gc
from evo_agents.hub.blobs.core import BlobStore, blob_key
from evo_agents.hub.tables import core as tables

REQUESTS_KIND = "kg-entity-requests"
ANSWERS_KIND = "kg-entity-answers"
MiB = 1024 * 1024
MAX_REQUESTS_BYTES = 64 * MiB
MAX_ANSWERS_BYTES = 8 * MiB
REQUESTS_FILE = "entity-requests.json"
REQUEST_KEYS = ("key", "item", "text", "node_kinds", "relations", "model")
OPTIONAL_KEYS = ("style", "task")  # absent from a closed mapping's requests, whose answers must stay the same


class RelayError(ValueError):
    pass


def write_requests(root: Path, outbox: list[dict]) -> tuple[Path, str, int, int] | None:
    path = root / REQUESTS_FILE
    if not outbox:
        path.unlink(missing_ok=True)
        return None
    rows = sorted(
        ({**{k: r.get(k) for k in REQUEST_KEYS}, **{k: r[k] for k in OPTIONAL_KEYS if r.get(k)}} for r in outbox),
        key=lambda r: str(r["key"]),
    )
    data = json.dumps({"version": 1, "requests": rows}, ensure_ascii=False, sort_keys=True).encode()
    if len(data) > MAX_REQUESTS_BYTES:
        raise RelayError(f"the deferred entity requests are {len(data)} bytes, over {MAX_REQUESTS_BYTES}")
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest(), len(data), len(rows)


def parse_requests(data: bytes) -> list[dict]:
    try:
        found = json.loads(data)
    except ValueError:
        raise RelayError("the entity requests are not JSON") from None
    rows = found.get("requests") if isinstance(found, dict) else None
    if not isinstance(rows, list):
        raise RelayError("the entity requests hold no list")
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("key"), str)]


def clean_answers(answers) -> dict[str, dict]:
    if not isinstance(answers, dict):
        raise RelayError("the answers are not an object of keys")
    found = {}
    for key, answer in answers.items():
        if not isinstance(key, str) or not isinstance(answer, dict):
            raise RelayError("each answer is an object under the key of its request")
        usage = answer.get("usage") if isinstance(answer.get("usage"), dict) else {}
        task = {}
        if isinstance(answer.get("decisions"), list):
            task["decisions"] = [d for d in answer["decisions"] if isinstance(d, dict)]
        if isinstance(answer.get("summary"), str):
            task["summary"] = answer["summary"]
        found[key] = {
            **task,
            "nodes": [n for n in answer.get("nodes") or [] if isinstance(n, dict)],
            "edges": [e for e in answer.get("edges") or [] if isinstance(e, dict)],
            "usage": {
                k: v
                for k, v in usage.items()
                if k in ("input_tokens", "output_tokens", "cost")
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
            },
        }
    return found


def encode_answers(answers: dict[str, dict]) -> tuple[bytes, str]:
    data = json.dumps({"version": 1, "answers": answers}, ensure_ascii=False, sort_keys=True).encode()
    return data, hashlib.sha256(data).hexdigest()


def read_answers(store: BlobStore, hashes: list[str]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for sha in hashes:
        sink = io.BytesIO()
        got = store.fetch(blob_key(sha), sink, MAX_ANSWERS_BYTES)
        if got is None or got[0] != sha:
            continue
        try:
            data = json.loads(sink.getvalue())
            found.update(clean_answers(data.get("answers") if isinstance(data, dict) else None))
        except (ValueError, RelayError):
            continue
    return found


async def answer_hashes(conn: AsyncConnection, project_id: int) -> list[str]:
    b = tables.blobs
    rows = await conn.execute(
        select(b.c.sha256).where(b.c.project_id == project_id, b.c.kind == ANSWERS_KIND).order_by(b.c.sha256)
    )
    return list(rows.scalars())


async def hold(
    conn: AsyncConnection,
    store: BlobStore,
    project_id: int,
    sha256: str,
    path: Path,
    size: int,
    kind: str,
    created_by: int | None,
) -> None:
    await blob_gc.lock_shared(conn)
    if await blob_gc.revive(conn, [sha256]):
        await asyncio.to_thread(store.put_file, sha256, path, replace=True)
    b = tables.blobs
    await conn.execute(
        pg_insert(b)
        .values(project_id=project_id, sha256=sha256, size=size, kind=kind, created_by=created_by)
        .on_conflict_do_nothing(index_elements=[b.c.project_id, b.c.sha256])
    )


def requests_of(coverage) -> tuple[str, int] | None:
    held = coverage.get("entity_requests") if isinstance(coverage, dict) else None
    if not isinstance(held, dict) or not isinstance(held.get("sha256"), str):
        return None
    count = held.get("count")
    return held["sha256"], int(count) if isinstance(count, int) else 0


async def latest_requests(conn: AsyncConnection, project_id: int) -> tuple[int, str, int] | None:
    k = tables.kg_builds
    row = (
        await conn.execute(
            select(k.c.id, k.c.coverage)
            .where(k.c.project_id == project_id, k.c.status == "succeeded")
            .order_by(k.c.id.desc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    found = requests_of(row.coverage)
    return None if found is None else (row.id, *found)


def prompt_line(project: str, count: int) -> str:
    return (
        f"\n\nThe latest knowledge-graph build of {project} left {count} item(s) for the entities step, which runs "
        f"Claude Code and which the hub cannot run. Before the lenses, run `evo-agents hub kg entities --project "
        f"{project}` once: it answers them on this run's login and the hub builds again. If it stops on a login or a "
        "limit, say so in one line and go on."
    )
