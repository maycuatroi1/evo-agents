"""Files a person attaches to a message to a run's agent or in a group chat (docs/hub.md, Attachments of messages).

The hub, its CLI and the worker share these names and limits, so this module imports nothing of the server."""

from __future__ import annotations

import re
from datetime import timedelta

KIND = "attachment"
MiB = 1024 * 1024
MAX_FILE_BYTES = 50 * MiB
MAX_PER_MESSAGE = 10
MAX_NAME_CHARS = 255
STALE_AFTER = timedelta(hours=24)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def check_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("an attachment needs a name")
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"an attachment's name is at most {MAX_NAME_CHARS} characters")
    if _CONTROL.search(name) or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError("an attachment's name is a file's own name: no slash, backslash or control character")
    return name


def too_large(size: int) -> str:
    return f"an attachment is at most {MAX_FILE_BYTES} bytes (50 MiB); this one is {size}"
