"""Group chats on the hub: people and agents of projects in one conversation (docs/hub.md, section Group chats)."""

from __future__ import annotations

import re
import unicodedata

from evo_agents.hub.api import route

MAX_TITLE_CHARS = 120
MAX_MESSAGE_BYTES = 16 * 1024
MAX_PEOPLE = 50
MAX_AGENTS = 10
MAX_MENTIONS = 20
MAX_EMOJI_KINDS = 20
MAX_ANSWER_PROMPT_CHARS = 4000
ANSWER_PROMPTS, ANSWER_WINDOW = 6, 60
MAX_EMOJI_CHARS = 16
MAX_NAME_CHARS = 100
MAX_GUEST_CHARS = 200

EYES, CHECK, CROSS, STOP = "\U0001f440", "✅", "❌", "⏹️"
STATUS_REACTIONS = {"leased": EYES, "done": CHECK, "failed": CROSS, "cancelled": STOP}
LOST_CAUSE = "lease_lost"

GROUP, DIRECT, SETTLE, ANSWER, REPLY = "group", "direct", "settle", "answer", "reply"
WORK = "work"
CHAT_KINDS = (GROUP, DIRECT, SETTLE, WORK)
ATTENDED = (DIRECT, SETTLE)
VIA = ("login", "handle", "project", "thread", DIRECT, SETTLE, ANSWER, REPLY)
PLUGIN_VIA = "plugin"
IMAGE_CHANGED = "image_changed"
MESSAGE_CHANGED = "message_changed"
EVENT_KINDS = (
    "message",
    "reaction_added",
    "reaction_removed",
    "member_added",
    "member_removed",
    IMAGE_CHANGED,
    MESSAGE_CHANGED,
)
NOTICE_MENTION, NOTICE_ADDED = "chat_mention", "chat_added"
NOTICE_MENTION_BRIDGE = "chat_mention_bridge"

GITHUB_AVATARS = "https://avatars.githubusercontent.com"  # the web's CSP img-src names this origin and no other
AVATAR_PIXELS = 96
FACES = 3
PREVIEW_CHARS = 140
PREVIEW_SOURCE = 2000

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)", re.M | re.S)
_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", re.S)
_MENTION = re.compile(r"(?<![\w@./-])@([A-Za-z0-9][A-Za-z0-9-]{0,99})")
_KEYCAP = "⃣"
_JOINERS = {"‍", "︎", "️", _KEYCAP}
_TAGS = range(0xE0020, 0xE0080)
_KEYCAP_BASES = set("#*0123456789")


def _blanked(match: re.Match) -> str:
    return " " * len(match.group(0))


def mention_names(text: str) -> list[str]:
    plain = _SPAN.sub(_blanked, _FENCE.sub(_blanked, text))
    names: list[str] = []
    for found in _MENTION.finditer(plain):
        name = found.group(1).lower()
        if name not in names:
            names.append(name)
            if len(names) == MAX_MENTIONS:
                break
    return names


def _emoji_char(ch: str, keycap: bool) -> bool:
    if ch in _JOINERS or ord(ch) in _TAGS:
        return True
    if keycap and ch in _KEYCAP_BASES:
        return True
    return unicodedata.category(ch) in ("So", "Sk")


def emoji_problem(text: str) -> str | None:
    if not text or len(text) > MAX_EMOJI_CHARS:
        return f"a reaction is one emoji of 1 to {MAX_EMOJI_CHARS} characters"
    keycap = _KEYCAP in text
    if not all(_emoji_char(ch, keycap) for ch in text):
        return f"{text!r} is not an emoji"
    if not any(unicodedata.category(ch) == "So" for ch in text) and not keycap:
        return f"{text!r} is not an emoji"
    return None


def status_reaction(state: str, *, lost: bool = False) -> tuple[str | None, tuple[str, ...]] | None:
    if lost and state == "failed":
        return None, (EYES,)
    emoji = STATUS_REACTIONS.get(state)
    if emoji is None:
        return None
    return emoji, (() if emoji == EYES else (EYES,))


def chat_link(chat_id: int, message_id: int | None = None) -> str:
    return f"/chats/{chat_id}" if message_id is None else f"/chats/{chat_id}?message={message_id}"


def image_url(chat_id: int, sha256: str | None) -> str | None:
    return None if sha256 is None else route("chats", chat_id, "image", v=sha256[:16])


def github_avatar(github_id: int | None) -> str | None:
    return None if github_id is None else f"{GITHUB_AVATARS}/u/{github_id}?s={AVATAR_PIXELS}&v=4"


_FENCE_LINE = re.compile(r"^[ \t]*(?:`{3,}|~{3,})[^\n]*$", re.M)
_IMAGE = re.compile(r"!\[([^\]\n]*)\]\([^)\n]*\)")
_LINK = re.compile(r"\[([^\]\n]+)\](?:\([^)\n]*\)|\[[^\]\n]*\])")
_AUTOLINK = re.compile(r"<((?:https?|mailto):[^>\s]+)>")
_TAG = re.compile(r"</?[A-Za-z][^>\n]*>")
_LINE_MARK = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\d{1,9}[.)][ \t]+)", re.M)
_RULE = re.compile(r"^[ \t]*(?:[-*_][ \t]*){3,}$", re.M)
_STRONG = re.compile(r"(\*\*|__|~~)(?=\S)(.+?)(?<=\S)\1")
_EMPHASIS = re.compile(r"(?<![\w*])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w*])")
_CODE = re.compile(r"(`+)(.+?)\1")


def preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    plain = _FENCE_LINE.sub(" ", text)
    plain = _RULE.sub(" ", plain)
    plain = _LINE_MARK.sub("", plain)
    plain = _IMAGE.sub(r"\1", plain)
    plain = _LINK.sub(r"\1", plain)
    plain = _AUTOLINK.sub(r"\1", plain)
    plain = _TAG.sub("", plain)
    plain = _CODE.sub(r"\2", plain)
    plain = _STRONG.sub(r"\2", plain)
    plain = _EMPHASIS.sub(r"\2", plain)
    line = " ".join(plain.split())
    if len(line) <= limit:
        return line
    return line[: limit - 1].rstrip() + "…"


MAX_ID = 2**63 - 1
_ID = "[1-9][0-9]{0,18}"
READ_REF = rf"^(?:(?:plugin\.chats:message:)?{_ID}|plugin\.chats:thread:{_ID}/{_ID})$"
_READ = re.compile(rf"(?:plugin\.chats:message:)?({_ID})|plugin\.chats:thread:({_ID})/({_ID})")


def read_ref(value) -> tuple[int, int | None, bool] | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    found = _READ.fullmatch(str(value).strip())
    if found is None:
        return None
    if found.group(1):
        named = int(found.group(1)), None, False
    else:
        named = int(found.group(3)), int(found.group(2)), True
    return named if max(named[0], named[1] or 0) <= MAX_ID else None
