"""The outputs of a run: the files its agent made that the hub keeps for the people who read the run.
Shared by the hub and the machines that send outputs, so standard library only."""

from __future__ import annotations

import mimetypes
import re
from pathlib import PurePosixPath
from urllib.parse import quote

KIND = "run-output"
SENT, TOOL, OUTPUTS = "sent", "tool", "outputs"
SOURCES = (SENT, TOOL, OUTPUTS)
KEPT_ORDER = {TOOL: 0, OUTPUTS: 1, SENT: 2}
KEPT_SOURCES = (SENT, OUTPUTS)
OUTPUTS_DIR = ".evo-run/outputs"

MiB = 1024 * 1024
MAX_FILE_BYTES = 200 * MiB
MAX_RUN_OUTPUTS = 500
MAX_RUN_BYTES = 1024 * MiB
MAX_BATCH = 100
MAX_ATTACHED = 20
MAX_NAME_CHARS = 255
MAX_CAPTION_CHARS = 2000
MAX_TOOL_CALL_CHARS = 200
MAX_INTERACTIVE_BYTES = 1 * MiB
DOWNLOAD_NAME_CHARS = 200

MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")

VIEWERS = ("image", "video", "audio", "pdf", "text", "html", "none")
IMAGE_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "image/svg+xml"}
)
VIDEO_TYPES = frozenset({"video/mp4", "video/webm", "video/quicktime", "video/ogg"})
AUDIO_TYPES = frozenset({"audio/mpeg", "audio/ogg", "audio/wav", "audio/webm", "audio/mp4", "audio/aac", "audio/flac"})
TEXT_TYPES = frozenset(
    {
        "application/json",
        "application/x-ndjson",
        "application/yaml",
        "application/x-yaml",
        "application/toml",
        "application/xml",
        "application/javascript",
        "application/x-sh",
        "application/sql",
    }
)
HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
SVG = "image/svg+xml"
PDF = "application/pdf"

# A CSP on media bytes holds only when they open as a page or frame, and only the hub's pages may frame them.
OPAQUE_POLICY = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
HTML_POLICY = "; ".join(
    (
        "default-src 'none'",
        "script-src 'unsafe-inline' 'unsafe-eval'",
        "style-src 'unsafe-inline'",
        "img-src data: blob:",
        "font-src data:",
        "media-src data: blob:",
        "connect-src 'none'",
        "form-action 'none'",
        "base-uri 'none'",
        "object-src 'none'",
        "frame-src 'none'",
        "worker-src 'none'",
        "frame-ancestors 'self'",
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads",
    )
)
# The CDNs serve versioned packages; an interactive answer still connects nowhere and posts no form.
CDN_HOSTS = ("https://esm.sh", "https://cdn.jsdelivr.net", "https://cdnjs.cloudflare.com")
_CDN = " ".join(CDN_HOSTS)
INTERACTIVE_POLICY = "; ".join(
    (
        "default-src 'none'",
        f"script-src 'self' 'unsafe-inline' 'unsafe-eval' {_CDN}",
        f"style-src 'self' 'unsafe-inline' {_CDN}",
        f"img-src 'self' data: blob: {_CDN}",
        f"font-src 'self' data: {_CDN}",
        "media-src data: blob:",
        "connect-src 'none'",
        "form-action 'none'",
        "base-uri 'none'",
        "object-src 'none'",
        "frame-src 'none'",
        "worker-src 'none'",
        "frame-ancestors 'self'",
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads",
    )
)
PDF_POLICY = "frame-ancestors 'self'"  # a browser's PDF viewer runs no script with the page's origin

_EXTENSIONS = {  # what mimetypes does not know, or guesses wrong for an agent's files (.ts is not an MPEG stream)
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".log": "text/plain",
    ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".toml": "application/toml",
    ".ts": "text/plain",
    ".tsx": "text/plain",
    ".jsx": "text/plain",
    ".py": "text/x-python",
    ".go": "text/plain",
    ".rs": "text/plain",
    ".sql": "application/sql",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
}


def check_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("an output needs a name")
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"an output's name is at most {MAX_NAME_CHARS} characters")
    if _CONTROL.search(name) or "\\" in name:
        raise ValueError("an output's name has no control character and no backslash")
    if name.startswith("/") or any(part in ("", ".", "..") for part in name.split("/")):
        raise ValueError("an output's name is a file's name, or a relative path without '.' or '..' parts")
    return name


def check_media_type(media_type: str) -> str:
    found = media_type.strip().lower()
    if not MEDIA_TYPE.fullmatch(found):
        raise ValueError(f"a media type is type/subtype with no parameters, not {media_type!r}")
    return found


def check_line(value: str | None, limit: int, what: str) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value or len(value) > limit or _CONTROL.search(value):
        raise ValueError(f"{what} is one line of 1 to {limit} characters")
    return value


def check_caption(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value or len(value) > MAX_CAPTION_CHARS:
        raise ValueError(f"a caption is 1 to {MAX_CAPTION_CHARS} characters")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", value):
        raise ValueError("a caption has no control character but line breaks and tabs")
    return value


def guess_media_type(name: str) -> str:
    suffix = PurePosixPath(name.replace("\\", "/")).suffix.lower()
    if suffix in _EXTENSIONS:
        return _EXTENSIONS[suffix]
    guessed, encoding = mimetypes.guess_type(f"x{suffix}", strict=False)
    if guessed is None or encoding is not None:
        return "application/octet-stream"
    return guessed.lower()


def viewer(media_type: str) -> str:
    if media_type in IMAGE_TYPES:
        return "image"
    if media_type in VIDEO_TYPES:
        return "video"
    if media_type in AUDIO_TYPES:
        return "audio"
    if media_type == PDF:
        return "pdf"
    if media_type in HTML_TYPES:
        return "html"
    if media_type.startswith("text/") or media_type in TEXT_TYPES:
        return "text"
    return "none"


def is_text(media_type: str) -> bool:
    return viewer(media_type) in ("text", "html") or media_type == SVG


def served_type(media_type: str) -> str:
    shown = viewer(media_type)
    if shown == "text":
        return "text/plain; charset=utf-8"
    if shown == "html":
        return "text/html; charset=utf-8"
    return media_type


def interactive_problem(media_type: str, size: int) -> str | None:
    if viewer(media_type) != "html":
        return f"an interactive answer is an HTML file (.html), not {media_type}"
    if size > MAX_INTERACTIVE_BYTES:
        return f"an interactive answer is at most {MAX_INTERACTIVE_BYTES} bytes, and this one has {size}"
    return None


def check_interactive(media_type: str, size: int) -> None:
    problem = interactive_problem(media_type, size)
    if problem is not None:
        raise ValueError(problem)


def content_policy(media_type: str, *, interactive: bool = False) -> str:
    shown = viewer(media_type)
    if shown == "html":
        return INTERACTIVE_POLICY if interactive else HTML_POLICY
    if shown == "pdf":
        return PDF_POLICY
    return OPAQUE_POLICY


def inline(media_type: str) -> bool:
    return viewer(media_type) != "none"


def download_name(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    safe = _UNSAFE.sub("_", base).strip("._") or "output"
    if len(safe) > DOWNLOAD_NAME_CHARS:
        _, dot, suffix = safe.rpartition(".")
        keep = f".{suffix[:16]}" if dot else ""
        safe = safe[: DOWNLOAD_NAME_CHARS - len(keep)].rstrip("._") + keep
    return safe


def content_disposition(name: str, attachment: bool) -> str:
    how = "attachment" if attachment else "inline"
    base = name.rsplit("/", 1)[-1]
    return f"{how}; filename=\"{download_name(name)}\"; filename*=UTF-8''{quote(base, safe='')}"


def parse_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    if header is None:
        return None
    unit, _, ranges = header.strip().partition("=")
    if unit.strip().lower() != "bytes" or "," in ranges:
        return None
    first_text, dash, last_text = ranges.strip().partition("-")
    if not dash or not (first_text.isdigit() or last_text.isdigit()):
        return None
    if (first_text and not first_text.isdigit()) or (last_text and not last_text.isdigit()):
        return None
    if not first_text:
        tail = int(last_text)
        if tail == 0 or size == 0:
            return False
        return max(size - tail, 0), size - 1
    first = int(first_text)
    last = int(last_text) if last_text else size - 1
    if first >= size or last < first:
        return False
    return first, min(last, size - 1)


LINK_SCHEME = "evo-output"
_SUFFIXES = {"image/jpeg": ".jpg", "image/svg+xml": ".svg", "text/plain": ".txt"}


def link_uri(sha256: str) -> str:
    return f"{LINK_SCHEME}:sha256:{sha256}"


def output_link(sha256: str, name: str, media_type: str, size: int) -> dict:
    return {"type": "resource_link", "uri": link_uri(sha256), "name": name, "mimeType": media_type, "size": size}


def suffix(media_type: str) -> str:
    if media_type in _SUFFIXES:
        return _SUFFIXES[media_type]
    return mimetypes.guess_extension(media_type, strict=False) or ""
