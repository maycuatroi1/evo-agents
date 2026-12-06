"""The result of a hub command that syncs files and reports on them, with its stderr lines."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TextIO

from evo_agents.clikit import NOTHING, Result, Stderr, Text, View


@dataclass(frozen=True)
class Reported(Result):
    after: View = NOTHING
    printed: bool = True

    def show(self, out: TextIO, as_json: bool) -> None:
        if self.printed:
            super().show(out, as_json)
        self.after.write(out)


def to_stderr(*lines: str) -> View:
    return Stderr(Text(*lines)) if lines else NOTHING
