"""Check that the hub's image holds the versions of uv.lock and nothing else (.github/workflows/images.yml).

Usage: ``image_matches_lock.py FREEZE LOCKED CORE_PLUGINS``; exit 1 names each distribution the lock does not pin."""

from __future__ import annotations

import re
import sys
from pathlib import Path

PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")
OWN = {"evo-ak", "pip"}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for line in path.read_text().splitlines():
        match = PIN.match(line.strip())
        if match:
            found.setdefault(normalize(match[1]), set()).add(match[2])
    return found


def main(argv: list[str]) -> int:
    freeze, locked, core = (Path(arg) for arg in argv)
    allowed = pins(locked)
    for name, versions in pins(core).items():
        allowed.setdefault(name, set()).update(versions)
    installed = pins(freeze)
    drift = [
        f"{name}=={version} (uv.lock: {', '.join(sorted(allowed[name])) if name in allowed else 'absent'})"
        for name, versions in sorted(installed.items())
        if name not in OWN
        for version in versions
        if version not in allowed.get(name, set())
    ]
    for line in drift:
        print(f"::error title=image off uv.lock::{line}")
    print(f"{len(installed)} distributions in the image, {len(drift)} off uv.lock")
    return 1 if drift or not installed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
