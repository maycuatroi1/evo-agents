"""The entity maps runs posted to the hub, written into the build cache for the entity_map step."""

from __future__ import annotations

import io
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.blobs.core import BlobStore, blob_key
from evo_agents.hub.tables import core as tables
from evo_agents.kg.entities import map as entity_map

MAP_KIND = "kg-entity-map"
MAX_MAP_BYTES = entity_map.MAX_BYTES


async def map_hashes(conn: AsyncConnection, project_id: int) -> list[str]:
    b = tables.blobs
    rows = await conn.execute(
        select(b.c.sha256).where(b.c.project_id == project_id, b.c.kind == MAP_KIND).order_by(b.c.sha256)
    )
    return list(rows.scalars())


def write_maps(store: BlobStore, root: Path, hashes: list[str]) -> int:
    folder = entity_map.maps_dir(root)
    wanted = set(hashes)
    if folder.is_dir():
        for path in folder.glob("*.json"):
            if path.stem not in wanted:
                path.unlink(missing_ok=True)
    count = 0
    for sha in hashes:
        path = folder / f"{sha}.json"
        if path.exists():
            count += 1
            continue
        sink = io.BytesIO()
        got = store.fetch(blob_key(sha), sink, MAX_MAP_BYTES)
        if got is None or got[0] != sha:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(sink.getvalue())
        tmp.replace(path)
        count += 1
    return count


__all__ = ["MAP_KIND", "MAX_MAP_BYTES", "map_hashes", "write_maps"]
