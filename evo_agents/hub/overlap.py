"""Whether a step about to run touches files another run of the same plan and repo is editing now, or names.
Pure functions over JSON values (docs/workers.md, Step runs that edit the same files)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from evo_agents.hub.sessions.facets import readers as facet_readers

EXTENSIONS = (
    "py|pyi|ts|tsx|js|jsx|mjs|css|html|md|rst|txt|yaml|yml|json|toml|ini|cfg|sql|sh|rs|go|java|kt|rb|lock|ipynb"
)
FILE = re.compile(rf"(?<![\w./-])((?:[\w.-]+/)*[\w-][\w.-]*\.(?:{EXTENSIONS}))(?![\w])")
FOLDER = re.compile(r"(?<![\w./-])((?:[\w.-]+/)+)(?![\w.-])")
MAX_PATHS = 50
MAX_SHOWN = 10


def step_paths(*texts: object) -> list[str]:
    found: dict[str, None] = {}
    for text in texts:
        if not isinstance(text, str):
            continue
        text = re.sub(r"\w+://\S+", " ", text)
        for pattern in (FILE, FOLDER):
            for match in pattern.finditer(text):
                path = match.group(1).lstrip("./")
                if path and len(found) < MAX_PATHS:
                    found.setdefault(path)
    return list(found)


def edited_paths(runtime: str | None, events: Iterable) -> list[str]:
    return list(facet_readers.run_facet(runtime, events).get("files_edited") or [])


def meets(path: str, edited: str) -> bool:
    edited = edited.replace("\\", "/")
    if path.endswith("/"):
        return f"/{path}" in f"/{edited}" or edited.startswith(path)
    return edited == path or edited.endswith(f"/{path}")


def overlapping(paths: Iterable[str], edited: Iterable[str]) -> list[str]:
    paths = list(paths)
    hit = [file for file in edited if any(meets(path, file) for path in paths)]
    return hit[:MAX_SHOWN]


def named_overlap(paths: Iterable[str], named: Iterable[str]) -> list[str]:
    named = list(named)
    hit = [path for path in paths if any(meets(path, other) or meets(other, path) for other in named)]
    return hit[:MAX_SHOWN]
