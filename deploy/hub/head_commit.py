"""Write the commit a build of the hub's image checked out to a file, for a build that passes no EVO_HUB_COMMIT.

Dokploy clones main and builds deploy/hub/docker-compose.yml from source, with no build argument naming the commit,
so the Dockerfile runs this with the build context mounted: it reads git's HEAD (a branch, through its loose ref or
packed-refs, or a detached commit) without git, which the image does not have, and writes the full commit to the file
``evo_agents.hub.nightly.COMMIT_FILE`` names. A context without .git, or a HEAD it cannot read, writes nothing and
exits 0: the build goes on and the hub compares its package version with nightly's instead.

Usage: python -I head_commit.py CONTEXT OUT
"""

import re
import sys
from pathlib import Path

COMMIT = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})$")


def head_commit(git: Path) -> str | None:
    """The commit HEAD of the repository at ``git`` (its .git directory) names, or None."""
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head.lower() if COMMIT.match(head.lower()) else None
        ref = head[len("ref: ") :]
        loose = git / ref
        if loose.is_file():
            commit = loose.read_text(encoding="utf-8").strip().lower()
            return commit if COMMIT.match(commit) else None
        packed = git / "packed-refs"
        for line in packed.read_text(encoding="utf-8").splitlines() if packed.is_file() else []:
            commit, _, name = line.partition(" ")
            if name == ref and COMMIT.match(commit.lower()):
                return commit.lower()
    except (OSError, UnicodeDecodeError):
        return None
    return None


def main(argv: list[str]) -> int:
    context, out = Path(argv[1]), Path(argv[2])
    git = context / ".git"
    commit = head_commit(git) if git.is_dir() else None
    if commit:
        out.write_text(commit + "\n", encoding="utf-8")
    print(f"head commit: {commit or 'unknown'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
