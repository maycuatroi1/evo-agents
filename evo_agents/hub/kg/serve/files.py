"""The head of a project's graph opened from its file (``evo_agents.kg.buildfile``): ``Held``, what a read gets, and
``load``, the opening of the hub worker's measures, which write a missing file from Postgres first."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.config.core import kg_files_of
from evo_agents.hub.kg.store.files import GraphFiles
from evo_agents.kg import settings as kg_settings

if TYPE_CHECKING:
    from evo_agents.kg.buildfile.view import BuildFile
    from evo_agents.kg.snapshot.core import SnapshotView


@dataclass(frozen=True)
class Held:
    build_id: int | None
    file: BuildFile
    opened_at: str | None = None

    @property
    def content_hash(self) -> str:
        return self.file.content_hash

    def view(
        self,
        reader: frozenset[str],
        ceiling: tuple[int, int] | None = None,
        tuning: kg_settings.Tuning = kg_settings.DEFAULT,
    ) -> SnapshotView:
        # FileView reads as SnapshotView does (tests/kg/test_build_file_golden.py), which the tools are typed against
        return cast("SnapshotView", self.file.view(reader, ceiling, tuning))


async def load(engine: AsyncEngine, project_id: int, data_dir: Path | str | None) -> Held | None:
    files = GraphFiles(kg_files_of(Path(data_dir or ".")))
    found = await files.opened(engine, project_id)
    if found is None and await files.pack(engine, project_id) is not None:
        found = await files.opened(engine, project_id)
    return None if found is None else Held(found.summary.get("build_id"), found)
