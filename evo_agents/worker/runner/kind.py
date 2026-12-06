"""What a kind of run brings to the Run that holds it (``RunKind``), the base of every kind of ``kinds.KINDS``."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run
    from evo_agents.worker.runner.directory import RunDirectory
    from evo_agents.worker.runner.traits import Kind


class RunKind:
    traits: ClassVar[Kind]
    parks: ClassVar[bool] = False
    chat: ClassVar[bool] = False
    watches: ClassVar[bool] = True
    uploads_diff: ClassVar[bool] = True
    leaves_branch: ClassVar[bool] = True

    run: Run
    directory: RunDirectory | None = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "traits" in cls.__dict__:
            cls.parks = cls.traits.parks

    def __init__(self, run: Run):
        self.run = run

    async def steps(self) -> None:
        raise NotImplementedError

    def watched(self) -> list[tuple[str, Path, str]]:
        if self.directory is None or not self.watches:
            return []
        return self.directory.watched()

    async def diff(self) -> bytes:
        if self.directory is None or not self.uploads_diff:
            return b""
        return await self.directory.diff()

    async def release_branch(self) -> None:
        if self.directory is not None and self.leaves_branch:
            await self.directory.release()
