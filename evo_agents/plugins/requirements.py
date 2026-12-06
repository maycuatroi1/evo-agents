"""The requirements file of an isolated plugin's backend, read and rewritten before pip sees it, so pip installs
only hashed wheels of the bundle (docs/plugins.md, The backend and its manifest)."""

from __future__ import annotations

import re
from dataclasses import dataclass

WHEELS = "wheels"
MAX_REQUIREMENTS = 500
VERSION = (
    r"(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*"
    r"(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?"
    r"(?:\+[a-z0-9]+(?:\.[a-z0-9]+)*)?"
)
REQUIREMENT = re.compile(rf"(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]{{0,98}}[A-Za-z0-9])?)==(?P<version>{VERSION})")
MAX_VERSION = 64
# pip reads a requirement ending like these as a local archive (pip._internal.utils.filetypes.ARCHIVE_EXTENSIONS)
ARCHIVE_SUFFIXES = (
    ".whl",
    ".zip",
    ".tar",
    ".tar.gz",
    ".tgz",
    ".tar.bz2",
    ".tbz",
    ".tar.xz",
    ".txz",
    ".tlz",
    ".tar.lz",
    ".tar.lzma",
)
HASH = re.compile(r"--hash=sha256:(?P<digest>[0-9a-fA-F]{64})")
SHOWN = 80
HOST_FORM = (
    f"the plugin host installs only lines `name==version --hash=sha256:<64 hex>`, from the wheels in {WHEELS}/ next "
    "to the file"
)


class RequirementsError(ValueError):
    """A requirements file the host refuses: the message names the line and the one form it accepts."""


@dataclass(frozen=True)
class Requirement:
    name: str
    version: str
    hashes: tuple[str, ...]

    def line(self) -> str:
        return f"{self.name}=={self.version} " + " ".join(f"--hash=sha256:{digest}" for digest in self.hashes)


def _logical_lines(text: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    pending, start = "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"(^|\s)#.*$", "", raw)
        if not pending:
            start = number
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        joined = (pending + line).strip()
        pending = ""
        if joined:
            out.append((start, joined))
    if pending.strip():
        out.append((start, pending.strip()))
    return out


def _requirement(number: int, line: str, form: str) -> Requirement:
    tokens = line.split()
    head = REQUIREMENT.fullmatch(tokens[0])
    if head is not None and (len(head["version"]) > MAX_VERSION or tokens[0].lower().endswith(ARCHIVE_SUFFIXES)):
        head = None
    hashes = [HASH.fullmatch(token) for token in tokens[1:]]
    if head is None or not hashes or not all(hashes):
        shown = line if len(line) <= SHOWN else line[:SHOWN] + "..."
        raise RequirementsError(f"line {number}: {form}; not {shown!r}")
    return Requirement(head["name"], head["version"], tuple(match["digest"].lower() for match in hashes))


def parse_requirements(text: str, *, form: str = HOST_FORM) -> list[Requirement]:
    """The requirements of ``text``; RequirementsError at the first line of any other form, saying ``form``."""
    lines = _logical_lines(text)
    if len(lines) > MAX_REQUIREMENTS:
        raise RequirementsError(f"{len(lines)} requirements, over the {MAX_REQUIREMENTS} the plugin host installs")
    return [_requirement(number, line, form) for number, line in lines]


def normalized(requirements: list[Requirement]) -> str:
    """The file pip reads: one validated line per requirement, nothing else."""
    return "".join(requirement.line() + "\n" for requirement in requirements)


__all__ = [
    "ARCHIVE_SUFFIXES",
    "HOST_FORM",
    "MAX_REQUIREMENTS",
    "SHOWN",
    "VERSION",
    "WHEELS",
    "Requirement",
    "RequirementsError",
    "normalized",
    "parse_requirements",
]
