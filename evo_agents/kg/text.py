"""Text helpers shared by connectors: markdown sections as fragments, heading slugs."""

from __future__ import annotations

import hashlib
import re

MAX_SLUG = 200  # characters of a heading slug; a longer one keeps its start and a hash of the whole (``bounded``)
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def slugify(title: str) -> str:
    """GitHub-style heading slug: lowercase, letters and digits kept (any script), spaces to hyphens."""
    title = re.sub(r"`([^`]*)`", r"\1", title).strip().lower()
    out = []
    for ch in title:
        if ch.isalnum() or ch in "-_":
            out.append(ch)
        elif ch.isspace():
            out.append("-")
    return bounded("".join(out) or "section")


def bounded(slug: str) -> str:
    """``slug`` when it has at most ``MAX_SLUG`` characters, else its start and 12 hex digits of its hash. A heading
    that swallowed a whole page (a draft pasted into one ``<h1>``) still makes an anchor, and so a section node id, that
    a key of the hub's tables can hold; the hash keeps two such headings apart."""
    if len(slug) <= MAX_SLUG:
        return slug
    digest = hashlib.sha256(slug.encode()).hexdigest()[:12]
    return slug[: MAX_SLUG - len(digest) - 1].rstrip("-") + "-" + digest


def split_markdown(text: str) -> list[dict]:
    """Split markdown into disjoint sections, one fragment per heading.

    Each line belongs to exactly one fragment, so a fragment is a clean ownership unit: changing one
    section changes exactly one fragment hash. Text before the first heading becomes ``_preamble``.
    Headings inside fenced code blocks are ignored.
    """
    lines = text.splitlines(keepends=True)
    sections: list[dict] = []
    current = {"anchor": "_preamble", "title": "", "level": 0, "start": 1, "lines": []}
    stack: list[tuple[int, str]] = []  # (level, anchor)
    used: dict[str, int] = {}
    fence: str | None = None

    def close(section: dict, end: int) -> None:
        body = "".join(section["lines"])
        if section["anchor"] == "_preamble" and not body.strip():
            return
        frag = {
            "anchor": section["anchor"],
            "level": section["level"],
            "text": body,
            "span": f"lines {section['start']}-{end}",
        }
        if section["title"]:
            frag["title"] = section["title"]
        if section.get("parent"):
            frag["parent"] = section["parent"]
        sections.append(frag)

    for number, line in enumerate(lines, start=1):
        fence_match = _FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence):
                fence = None
        heading = None if fence is not None or fence_match else _HEADING.match(line.rstrip("\n"))
        if heading:
            close(current, number - 1)
            level = len(heading.group(1))
            title = heading.group(2).strip()
            base = slugify(title)
            count = used.get(base, 0)
            used[base] = count + 1
            anchor = base if count == 0 else f"{base}-{count}"
            while stack and stack[-1][0] >= level:
                stack.pop()
            parent = stack[-1][1] if stack else None
            stack.append((level, anchor))
            current = {
                "anchor": anchor,
                "title": title,
                "level": level,
                "start": number,
                "lines": [line],
                "parent": parent,
            }
        else:
            current["lines"].append(line)
    close(current, len(lines))
    return sections


def _blocks(lines: list[str]) -> list[list[int]]:
    """The line indexes of each block: a paragraph (lines up to a blank line) or a fenced code block whole."""
    blocks: list[list[int]] = []
    current: list[int] = []
    fence: str | None = None
    for i, line in enumerate(lines):
        fence_match = _FENCE.match(line)
        opens = fence is None and fence_match is not None
        if opens and current:
            blocks.append(current)
            current = []
        current.append(i)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence):
                fence = None
                blocks.append(current)
                current = []
        elif fence is None and not line.strip():
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _pieces(lines: list[str], blocks: list[list[int]], max_chars: int) -> list[list[int]]:
    """The blocks, each one longer than ``max_chars`` cut between its lines."""
    pieces: list[list[int]] = []
    for block in blocks:
        size = sum(len(lines[i]) for i in block)
        if size <= max_chars:
            pieces.append(block)
            continue
        part: list[int] = []
        held = 0
        for i in block:
            if part and held + len(lines[i]) > max_chars:
                pieces.append(part)
                part, held = [], 0
            part.append(i)
            held += len(lines[i])
        if part:
            pieces.append(part)
    return pieces


def split_passages(text: str, start: int, max_chars: int) -> list[dict]:
    """``text``, whose first line is line ``start`` of its file, cut into passages of about ``max_chars`` at most:
    ``{"start", "end", "text"}``, line numbers of the file, in order, every line in one passage. A cut falls between
    blocks, a block being a paragraph (lines up to a blank line) or a fenced code block whole; a block longer than
    ``max_chars`` is cut between its lines, and a line longer than that is a passage of its own."""
    lines = text.splitlines(keepends=True)
    out: list[dict] = []
    group: list[int] = []
    held = 0
    for piece in _pieces(lines, _blocks(lines), max_chars):
        size = sum(len(lines[i]) for i in piece)
        if group and held + size > max_chars:
            out.append(_passage(lines, group, start))
            group, held = [], 0
        group += piece
        held += size
    if group:
        out.append(_passage(lines, group, start))
    return [p for p in out if p["text"].strip()]


def _passage(lines: list[str], indexes: list[int], start: int) -> dict:
    return {
        "start": start + indexes[0],
        "end": start + indexes[-1],
        "text": "".join(lines[i] for i in indexes),
    }
