"""The files a core plugin keeps in its own folder of the hub's blob store (API 1.9): the types it may keep, how large
one may be, and what the hub answers of a file."""

from __future__ import annotations

from dataclasses import dataclass

MAX_FILE_BYTES: int = 10 * 1024 * 1024  # 10 MiB, one file
FILE_TYPES: tuple[str, ...] = ("image/png", "image/jpeg", "image/webp", "image/gif")


@dataclass(frozen=True)
class StoredFile:
    """A file of the plugin's folder in one project: its name there, its media type (one of FILE_TYPES, which the
    name's extension says) and its size in bytes."""

    name: str
    media_type: str
    size: int


@dataclass(frozen=True)
class FileContent:
    """A file of the plugin's folder read whole: its name, its media type and its bytes."""

    name: str
    media_type: str
    data: bytes
