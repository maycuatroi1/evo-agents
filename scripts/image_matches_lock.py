"""Check that the hub's image holds the versions of uv.lock and nothing else (.github/workflows/images.yml).

    docker run --rm IMAGE pip freeze --all > freeze.txt
    uv export --frozen --no-emit-project --no-dev --no-hashes --extra hub-server ... > locked.txt
    python scripts/image_matches_lock.py freeze.txt locked.txt deploy/hub/core-plugins.txt

Every distribution of the image must be a line of the export at the same version (a name the lock pins twice, under
two markers, may be either), a core plugin of core-plugins.txt at its version, or evo-ak and the virtualenv's pip.
Exit 1 naming each one that is not: the Dockerfile resolved something again instead of installing the lock.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")
OWN = {"evo-ak", "pip"}  # the package built from the checkout, and the venv's pip


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> dict[str, set[str]]:
    """name -> the versions the requirements file pins it at."""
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
