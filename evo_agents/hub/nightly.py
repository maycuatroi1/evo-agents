"""Where the tag nightly of evo-agents points, as the hub reads it once a minute for all its workers (the job
``hub.read_nightly`` of ``evo_agents.hub.worker``) and keeps it in hub_nightly for the api, which hands it to every
daemon in its heartbeat answer.

The hub's image has no git, and the GitHub API without a token allows 60 requests an hour from one address, exactly
the pace of the job. So the hub speaks git's own HTTP protocol, version 2, the way ``git ls-remote`` does: one POST of
the command ls-refs to ``<repo>.git/git-upload-pack``, asking for the tag alone (ref-prefix) and for the commit an
annotated tag points to (peel). That endpoint is not counted against the API's quota, and the answer is one line.

A read that fails leaves the row as it was, with the time of the last read that succeeded, and logs one line; until a
read succeeds there is no row, and the heartbeat answer carries no nightly.

The hub's own build and whether it runs behind nightly (plan customer-hub-ops-from-cli, criterion a4). The package
version is always known; the commit when the image was built with the build argument EVO_HUB_COMMIT
(deploy/hub/Dockerfile), or from a context holding git's HEAD, which deploy/hub/head_commit.py writes to COMMIT_FILE
(an image Dokploy builds from its clone); a build with neither knows no commit. So the hub also keeps the version at
nightly's commit (hub_nightly.version), read from ``evo_agents/__init__.py`` at that commit on raw.githubusercontent.com
once a commit (again while it fails), and ``behind`` compares: with its own commit, the hub runs behind when nightly is
another commit whose version is not older than its own; without, when nightly's version is newer than its own. Unknown
(None) until both nightly and its version were read. Each read keeps when the hub began to run behind
(hub_nightly.behind_since), which the notice of evo_agents.hub.server.health counts its 24 hours from.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import httpx
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents import __version__
from evo_agents.hub.runs.core import NIGHTLY_REPO_URL, NIGHTLY_TAG
from evo_agents.hub.tables import core as tables
from evo_agents.plugins.compat import SpecError, version_key

log = logging.getLogger(__name__)

REF = f"refs/tags/{NIGHTLY_TAG}"
UPLOAD_PACK_URL = f"{NIGHTLY_REPO_URL}.git/git-upload-pack"
READ_TIMEOUT = 20.0  # seconds; the job runs every minute
COMMIT = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})$")  # evo_agents.hub.server.runs.models.OBJECT_NAME
HEADERS = {
    "Git-Protocol": "version=2",
    "Content-Type": "application/x-git-upload-pack-request",
    "Accept": "application/x-git-upload-pack-result",
    "User-Agent": f"git/evo-agents-hub-{__version__}",
}
DELIM, FLUSH = b"0001", b"0000"
COMMIT_ENV = "EVO_HUB_COMMIT"  # the commit the image was built from: the Dockerfile's build argument of the same name
COMMIT_FILE = Path("/etc/evo-hub-commit")  # the same, read from git's HEAD by deploy/hub/head_commit.py at build time
VERSION_URL = (
    NIGHTLY_REPO_URL.replace("https://github.com/", "https://raw.githubusercontent.com/")
    + "/{commit}/evo_agents/__init__.py"
)
VERSION_LINE = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)


def build_commit() -> str | None:
    """The commit the hub's image was built from: EVO_HUB_COMMIT, else the file ``COMMIT_FILE`` the build wrote from
    git's HEAD; None when neither holds a full commit."""
    commit = os.environ.get(COMMIT_ENV, "").strip().lower()
    if not commit:
        try:
            commit = COMMIT_FILE.read_text(encoding="utf-8").strip().lower()
        except (OSError, UnicodeDecodeError):
            return None
    return commit if COMMIT.match(commit) else None


def behind(
    nightly_commit: str | None,
    nightly_version: str | None,
    commit: str | None = None,
    version: str | None = None,
) -> bool | None:
    """Whether a hub of ``version`` (this package's by default) and ``commit`` when known runs behind nightly at
    ``nightly_commit``, whose package version is ``nightly_version``; None while either is unknown."""
    if nightly_commit is None or nightly_version is None:
        return None
    version = version or __version__
    try:
        theirs, ours = version_key(nightly_version), version_key(version)
    except SpecError:
        return None
    if commit is not None:
        return commit != nightly_commit and theirs >= ours
    return theirs > ours


def pkt_line(text: str) -> bytes:
    """One pkt-line of git's protocol: its length in four hexadecimal digits, the 4 included, then the text."""
    data = text.encode()
    return f"{len(data) + 4:04x}".encode() + data


LS_REFS = pkt_line("command=ls-refs\n") + DELIM + pkt_line("peel\n") + pkt_line(f"ref-prefix {REF}\n") + FLUSH


def pkt_lines(body: bytes) -> list[str]:
    """The texts of the pkt-lines of ``body``, flush and delimiter packets left out; ValueError when it is not
    pkt-lines."""
    lines, at = [], 0
    while at < len(body):
        size = int(body[at : at + 4].decode("ascii"), 16)
        if size < 4:  # 0000 flush, 0001 delimiter, 0002 response end
            at += 4
            continue
        if at + size > len(body):
            raise ValueError("a pkt-line runs past the end of the answer")
        lines.append(body[at + 4 : at + size].decode().rstrip("\n"))
        at += size
    return lines


def parse_ls_refs(body: bytes) -> str | None:
    """The commit of the tag in an answer to LS_REFS: what an annotated tag peels to, else what the tag names."""
    for line in pkt_lines(body):
        oid, _, rest = line.partition(" ")
        ref, *attributes = rest.split(" ")
        if ref != REF:
            continue
        peeled = [value for value in attributes if value.startswith("peeled:")]
        commit = peeled[0].removeprefix("peeled:") if peeled else oid
        return commit if COMMIT.match(commit) else None
    return None


async def read_commit(client: httpx.AsyncClient | None = None) -> str:
    """The commit nightly points to now; LookupError says why it could not be read."""
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=READ_TIMEOUT) as own:
                response = await own.post(UPLOAD_PACK_URL, content=LS_REFS, headers=HEADERS)
        else:
            response = await client.post(UPLOAD_PACK_URL, content=LS_REFS, headers=HEADERS)
        response.raise_for_status()
        commit = parse_ls_refs(response.content)
    except (httpx.HTTPError, ValueError, UnicodeDecodeError) as exc:
        raise LookupError(f"{type(exc).__name__}: {exc}"[:500]) from exc
    if commit is None:
        raise LookupError(f"{NIGHTLY_REPO_URL} has no tag {NIGHTLY_TAG}")
    return commit


async def read_version(commit: str, client: httpx.AsyncClient | None = None) -> str:
    """The package version at ``commit``; LookupError says why it could not be read."""
    url = VERSION_URL.format(commit=commit)
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=READ_TIMEOUT) as own:
                response = await own.get(url, headers={"User-Agent": HEADERS["User-Agent"]})
        else:
            response = await client.get(url, headers={"User-Agent": HEADERS["User-Agent"]})
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise LookupError(f"{type(exc).__name__}: {exc}"[:500]) from exc
    found = VERSION_LINE.search(response.text)
    if found is None:
        raise LookupError(f"no __version__ in evo_agents/__init__.py at {commit}")
    return found[1]


async def refresh(engine: AsyncEngine, read=read_commit, read_at_commit=read_version) -> dict:
    """Read where nightly points and keep it with the time of the read, the version at that commit (read once a
    commit) and since when the hub runs behind it; a read that fails keeps what was there and logs one line."""
    nightly = tables.hub_nightly
    try:
        commit = await read()
    except LookupError as exc:
        async with engine.connect() as conn:
            kept = (await conn.execute(nightly.select())).one_or_none()
        held = {"commit": kept.commit_sha, "read_at": kept.read_at.isoformat()} if kept else {}
        log.warning("nightly not read, the last read kept", extra={"error": str(exc), **held})
        return {"read": False, "error": str(exc), **held}
    async with engine.connect() as conn:
        kept = (await conn.execute(nightly.select())).one_or_none()
    version = kept.version if kept is not None and kept.commit_sha == commit else None
    if version is None:
        try:
            version = await read_at_commit(commit)
        except LookupError as exc:
            log.warning("the version at nightly not read", extra={"error": str(exc), "commit": commit})
    late = behind(commit, version, build_commit())
    since = func.now() if late else None
    if late and kept is not None and kept.behind_since is not None:
        since = kept.behind_since
    if late is None:  # unknown: the hub keeps the time it began to run behind until it knows again
        since = kept.behind_since if kept is not None else None
    values = {"commit_sha": commit, "read_at": func.now(), "version": version, "behind_since": since}
    statement = insert(nightly).values(id=1, **values)
    statement = statement.on_conflict_do_update(index_elements=[nightly.c.id], set_=values).returning(
        nightly.c.read_at, nightly.c.behind_since
    )
    async with engine.begin() as conn:
        read_at, behind_since = (await conn.execute(statement)).one()
    return {
        "read": True,
        "commit": commit,
        "read_at": read_at.isoformat(),
        "version": version,
        "behind": late,
        "behind_since": behind_since.isoformat() if behind_since else None,
    }
