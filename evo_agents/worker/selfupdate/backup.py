"""A copy of the install, made before ``uv tool install`` goes over it and put back when the update fails."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterable
from pathlib import Path

DIR_MODE = 0o700
ENV = "env"
COMMANDS = "commands"
MANIFEST = "commands.json"
KEPT = "KEPT"


class Kept(OSError):
    pass


def kept(place: Path) -> str | None:
    try:
        return (Path(place) / KEPT).read_text(encoding="utf-8").strip() or "a failed update"
    except OSError:
        return None


def drop(place: Path) -> None:
    if kept(place) is None:
        shutil.rmtree(place, ignore_errors=True)


def keep(place: Path, why: str) -> None:
    if (Path(place) / ENV).is_dir():
        (Path(place) / KEPT).write_text(why + "\n", encoding="utf-8")


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def take(prefix: Path, commands: Iterable[Path], place: Path) -> None:
    place = Path(place)
    why = kept(place)
    if why is not None:
        raise Kept(f"a copy of the install kept after an update whose put-back failed is at {place} ({why})")
    shutil.rmtree(place, ignore_errors=True)
    try:
        place.mkdir(mode=DIR_MODE, parents=True)
        shutil.copytree(prefix, place / ENV, symlinks=True)
        manifest = []
        for index, command in enumerate(commands):
            if command.is_symlink():
                manifest.append({"path": str(command), "link": os.readlink(command)})
            elif command.is_file():
                (place / COMMANDS).mkdir(mode=DIR_MODE, exist_ok=True)
                shutil.copy2(command, place / COMMANDS / str(index))
                manifest.append({"path": str(command), "copy": str(index)})
        (place / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    except BaseException:
        shutil.rmtree(place, ignore_errors=True)
        raise


def restore(place: Path, prefix: Path) -> None:
    place, prefix = Path(place), Path(prefix)
    manifest = json.loads((place / MANIFEST).read_text(encoding="utf-8"))
    if not (place / ENV).is_dir():
        raise FileNotFoundError(f"no copy of the install at {place / ENV}")
    _remove(prefix)
    shutil.move(place / ENV, prefix)
    for item in manifest:
        path = Path(item["path"])
        _remove(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if item.get("link") is not None:
            os.symlink(item["link"], path)
        else:
            shutil.copy2(place / COMMANDS / item["copy"], path)
