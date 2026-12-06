"""``--attach FILE`` of ``hub run send`` and ``hub chat send``: upload files before the message names them."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from evo_agents.hub import attachments
from evo_agents.hub.outputs import guess_media_type

ATTACH_HELP = f"attach this file (at most {attachments.MAX_FILE_BYTES // attachments.MiB} MiB); repeat it, up to "
ATTACH_HELP += f"{attachments.MAX_PER_MESSAGE} files; with a file, TEXT may be left out"


def checked(paths: list[str]) -> list[Path]:
    if len(paths) > attachments.MAX_PER_MESSAGE:
        raise ValueError(f"{len(paths)} files, over the {attachments.MAX_PER_MESSAGE} a message takes")
    files = []
    for given in paths:
        path = Path(given)
        if not path.is_file():
            raise ValueError(f"{given}: no such file")
        attachments.check_name(path.name)
        size = path.stat().st_size
        if size > attachments.MAX_FILE_BYTES:
            raise ValueError(f"{given}: {attachments.too_large(size)}")
        files.append(path)
    return files


def upload(hub, target: str, files: list[Path]) -> list[int]:
    ids = []
    for path in files:
        found = hub.upload(f"{target}/attachments?name={quote(path.name, safe='')}", path, guess_media_type(path.name))
        ids.append(found["id"])
    return ids


def describe(files: list[dict] | None) -> str:
    return "; ".join(f"{f['name']} ({f['size']} bytes)" for f in files or [])
