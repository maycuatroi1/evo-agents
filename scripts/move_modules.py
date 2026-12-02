"""Move modules of evo_agents to new dotted names and rewrite every reference to them.

    python scripts/move_modules.py evo_agents.hub.local_sync=evo_agents.hub.local.sync [OLD=NEW ...]

Each module moves with ``git mv``; a parent of NEW that is no package yet gets an ``__init__.py`` with a placeholder
docstring to write. Every tracked text file outside ``web/`` then changes:

- ``from PARENT import a, LEAF, b``, where ``PARENT.LEAF`` moved, becomes ``from PARENT import a, b`` and
  ``from NEW_PARENT import NEW_LEAF as LEAF``: the name the code uses stays, so its body and the tests that patch it
  through the module object need no change;
- the dotted name OLD, alone or followed by ``.name`` (imports, ``mock.patch`` targets, docs), becomes NEW;
- the path ``evo_agents/.../old.py`` (docs, ``tests/type_baseline.json``) becomes the new path.

Afterwards it runs ``ruff check --fix --select I`` and ``ruff format`` on the Python files it changed. Read the diff:
an import statement that held a comment is rewritten without it and is listed at the end.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".py", ".md", ".json", ".toml", ".yaml", ".yml", ".txt", ".cfg", ".ini", ".sh", ".mdc"}
IMPORT = re.compile(
    r"^(?P<indent>[ \t]*)from[ \t]+(?P<module>[\w.]+)[ \t]+import[ \t]+"
    r"(?P<names>\([^()]*\)|[^\n]*)",
    re.M,
)


def module_path(dotted: str) -> Path:
    return ROOT / (dotted.replace(".", "/") + ".py")


def parse_moves(pairs: list[str]) -> dict[str, str]:
    moves = {}
    for pair in pairs:
        old, sep, new = pair.partition("=")
        if not sep or not old or not new:
            sys.exit(f"not OLD=NEW: {pair}")
        if not module_path(old).is_file():
            sys.exit(f"no module {old} at {module_path(old).relative_to(ROOT)}")
        moves[old] = new
    return moves


def move_files(moves: dict[str, str]) -> None:
    for old, new in moves.items():
        target = module_path(new)
        package = target.parent
        package.mkdir(parents=True, exist_ok=True)
        for folder in [package, *package.parents]:
            if folder == ROOT / "evo_agents" or ROOT not in folder.parents:
                break
            init = folder / "__init__.py"
            if not init.exists():
                init.write_text(f'"""TODO: what the package {folder.relative_to(ROOT)} holds."""\n')
                subprocess.run(["git", "add", str(init)], cwd=ROOT, check=True)
        subprocess.run(["git", "mv", str(module_path(old)), str(target)], cwd=ROOT, check=True)


def split_names(names: str) -> tuple[list[tuple[str, str | None]], str]:
    """The items of an import's name list and the comments it held, joined."""
    comments = " ".join(re.findall(r"#[^\n]*", names))
    body = re.sub(r"#[^\n]*", "", names).strip().strip("()").replace("\\\n", " ")
    items = []
    for part in body.split(","):
        words = part.split()
        if not words:
            continue
        items.append((words[0], words[2] if len(words) == 3 and words[1] == "as" else None))
    return items, comments


def rewrite_imports(text: str, leaves: dict[tuple[str, str], str], noted: list[str], where: str) -> str:
    def replace(match: re.Match[str]) -> str:
        module, indent = match["module"], match["indent"]
        items, comments = split_names(match["names"])
        moved = [(name, alias) for name, alias in items if (module, name) in leaves]
        if not moved:
            return match[0]
        if comments:
            noted.append(f"{where}: {match[0].strip()[:120]}")
        kept = [f"{name} as {alias}" if alias else name for name, alias in items if (module, name) not in leaves]
        lines = [f"{indent}from {module} import {', '.join(kept)}"] if kept else []
        for name, alias in moved:
            new_parent, _, new_leaf = leaves[(module, name)].rpartition(".")
            local = alias or name
            lines.append(f"{indent}from {new_parent} import {new_leaf}" + (f" as {local}" if local != new_leaf else ""))
        return "\n".join(lines)

    return IMPORT.sub(replace, text)


def rewrite(text: str, moves: dict[str, str]) -> str:
    """``text`` with each OLD as NEW, in one pass: a module that becomes a package of its own name (``x`` to
    ``x.core``) leaves alone the ``x.gate`` another move just wrote."""
    olds = sorted(moves, key=len, reverse=True)
    dotted = "|".join(re.escape(old) for old in olds)
    text = re.sub(rf"(?<![\w.])({dotted})(?!\w)", lambda m: moves[m[1]], text)
    paths = {old.replace(".", "/"): new.replace(".", "/") for old, new in moves.items()}
    slashed = "|".join(re.escape(old.replace(".", "/")) for old in olds)
    return re.sub(rf"(?<!\w)({slashed})(?=\.py\b|(?![\w/]))", lambda m: paths[m[1]], text)


def tracked_text_files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [
        ROOT / name
        for name in listed.splitlines()
        if Path(name).suffix in TEXT and not name.startswith(("web/", "build/")) and (ROOT / name).is_file()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("moves", nargs="+", metavar="OLD=NEW")
    moves = parse_moves(parser.parse_args().moves)
    move_files(moves)
    leaves = {tuple(old.rsplit(".", 1)): new for old, new in moves.items()}
    noted: list[str] = []
    changed = []
    for path in tracked_text_files():
        before = path.read_text(encoding="utf-8")
        after = rewrite(before, moves)
        if path.suffix == ".py":  # after rewrite, which would take the NEW parent x of x.py moved to x/core.py for x
            after = rewrite_imports(after, leaves, noted, str(path.relative_to(ROOT)))
        if after != before:
            path.write_text(after, encoding="utf-8")
            changed.append(path)
    python = [str(p) for p in changed if p.suffix == ".py"]
    if python:
        subprocess.run(["ruff", "check", "--fix", "--select", "I", "--quiet", *python], cwd=ROOT, check=False)
        subprocess.run(["ruff", "format", "--quiet", *python], cwd=ROOT, check=False)
    print(f"{len(moves)} module(s) moved, {len(changed)} file(s) rewritten")
    for line in noted:
        print(f"check the comment of: {line}")


if __name__ == "__main__":
    main()
