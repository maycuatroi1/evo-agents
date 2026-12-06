"""The head of a project's graph opened from its file (``evo_agents.kg.buildfile``) by the hub worker's measures,
which write the file from Postgres first when it is missing: they run outside the api."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.config.core import kg_files_of
from evo_agents.hub.kg.serve.snapshots import Held
from evo_agents.hub.kg.store.files import GraphFiles


async def load(engine: AsyncEngine, project_id: int, data_dir: Path | str | None) -> Held | None:
    files = GraphFiles(kg_files_of(Path(data_dir or ".")))
    found = await files.opened(engine, project_id)
    if found is None and await files.pack(engine, project_id) is not None:
        found = await files.opened(engine, project_id)
    return None if found is None else Held(found.summary.get("build_id"), found)
