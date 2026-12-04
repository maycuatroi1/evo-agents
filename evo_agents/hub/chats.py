"""Group chats on the hub: people and agents of projects in one conversation (``docs/hub.md``, section "Group chats").

A chat has a title, members (people by login, agents by handle) and messages. A message may answer another, which puts
it in that message's thread; a thread has one level, so ``thread_root_id`` always names the first message of it. When a
message is sent, the hub reads its mentions once (``mention_names``) and keeps them with it: ``@`` followed by a name of
``[a-z0-9-]``, not right after a letter, digit, ``@``, ``.``, ``/`` or ``-`` (so an e-mail address is no mention), and
not inside a code span or a fenced code block, ignoring case. A name resolves among the chat's members only: a
person's login, an agent's handle, or a project's name, which is the handle of that project's default agent.

A chat is of one of CHAT_KINDS, which the hub keeps with it: a group chat (GROUP), which any member adds people and
agents to; a direct chat (DIRECT) of one person and one agent, which that person opens with the agent's handle and
whose members never change; or a settle chat (SETTLE), a group chat the hub opens for something members settle with
one agent, such as the conflicts @ba found in a version of a BA document (the core plugin srs). A direct or a settle
chat names its agent (ATTENDED): each message of a person whose mentions do not reach it is work for it, as if it
mentioned it (``via`` DIRECT, or SETTLE), and in a settle chat a member who only reads the agent's project wakes it too.
A work chat (WORK) is a group chat the hub opens for one trace of an agent system, at its first hand-off, where the
agents of the system that the work goes to answer in threads of their own (``evo_agents.hub.server.work_chats``);
everything else treats it as a group chat.

A group chat may have an image, which its members set (``image_url``); a direct chat has none, since its face is its
agent's avatar. A person shows with the avatar of their GitHub account (``github_avatar``), the one image the web
loads from outside the hub. The list of chats shows each chat's last message as one short line of plain text
(``preview``).

A reaction is one emoji of one person or agent on one message (``emoji_problem`` says what is one); a message carries
at most MAX_EMOJI_KINDS different ones. An agent's reactions are set by rule, never by a model: STATUS_REACTIONS names
the one a run of the agent puts on the message that started it as the run moves (eyes when a worker claims it, a check
mark when it is done, a cross when it failed, a stop sign when it was cancelled), and each of those takes the eyes
off; the last attempt of a run lost takes them off and puts nothing.

In a group chat, a person's message that mentions no one and answers a message an agent of the chat wrote
(``reply_to`` names it, as a reply in a bridged group does) is work for that agent, as if it mentioned it (``via``
REPLY), in the sender's session of the thread.

An agent may answer with an interactive answer, an HTML output it marked (``evo_agents.hub.outputs``), which the web
shows inside the message. A person's message sent from one (``from_answer``) goes in the thread of the message that
carries it, to the agent that wrote it, as a mention ``via`` ANSWER: 1 to MAX_ANSWER_PROMPT_CHARS characters of text,
at most ANSWER_PROMPTS of a person in ANSWER_WINDOW seconds.

Standard library only: the command line imports this module on a core install.
"""

from __future__ import annotations

import re
import unicodedata

from evo_agents.hub.api import route

MAX_TITLE_CHARS = 120
MAX_MESSAGE_BYTES = 16 * 1024  # of UTF-8, as an author run's chat message (``author.MAX_CHAT_BYTES``)
MAX_PEOPLE = 50  # people in one chat, its creator included
MAX_AGENTS = 10  # agents in one chat
MAX_MENTIONS = 20  # names of one message the hub reads; the ones after are text
MAX_EMOJI_KINDS = 20  # different emoji on one message
MAX_ANSWER_PROMPT_CHARS = 4000  # of a message a person sends from an interactive answer, trimmed
ANSWER_PROMPTS, ANSWER_WINDOW = 6, 60  # messages a person sends from interactive answers in that many seconds
MAX_EMOJI_CHARS = 16  # code points of one emoji: a ZWJ family with skin tones fits
MAX_NAME_CHARS = 100  # of a mentioned name: a handle's bound
MAX_GUEST_CHARS = 200  # of a guest's name, a bridged group's sender who linked no account of the hub (0266)

EYES, CHECK, CROSS, STOP = "\U0001f440", "✅", "❌", "⏹️"
# The reaction a run of an agent puts on the message that started it, by the state it moves to; the hub takes EYES
# off when it puts any other. A run that is lost and tried again keeps its EYES; a cancelled one gets the neutral STOP,
# since nothing went wrong; the last attempt of a lost one gets none (``status_reaction``, ``lost``).
STATUS_REACTIONS = {"leased": EYES, "done": CHECK, "failed": CROSS, "cancelled": STOP}
LOST_CAUSE = "lease_lost"  # the failure_cause of a run whose last attempt the reaper failed: its worker went away

GROUP, DIRECT, SETTLE, ANSWER, REPLY = "group", "direct", "settle", "answer", "reply"
WORK = "work"
CHAT_KINDS = (GROUP, DIRECT, SETTLE, WORK)
ATTENDED = (DIRECT, SETTLE)  # the kinds that name an agent (chats.direct_profile_id) each message of a person wakes
# How a mention reached its member; thread: no @, a chat of one person; direct: no @ of the agent, a direct chat;
# settle: no @ of the agent, a settle chat; answer: sent from an interactive answer of the agent; reply: no @ of
# anyone, a reply to a message the agent wrote in a group chat
VIA = ("login", "handle", "project", "thread", DIRECT, SETTLE, ANSWER, REPLY)
# The ``via`` of a message an isolated plugin posted through the API for plugins; its audit row names the plugin. No
# channel of a core plugin may take it as its kind (``evo_agents.plugins.manifest``)
PLUGIN_VIA = "plugin"
IMAGE_CHANGED = "image_changed"  # a member set the chat's image or took it off
MESSAGE_CHANGED = "message_changed"  # a message reads otherwise now: outputs of its run went under it (0089)
EVENT_KINDS = (
    "message",
    "reaction_added",
    "reaction_removed",
    "member_added",
    "member_removed",
    IMAGE_CHANGED,
    MESSAGE_CHANGED,
)
NOTICE_MENTION, NOTICE_ADDED = "chat_mention", "chat_added"  # the kinds of notice a chat sends (``runs.NOTICE_KINDS``)
NOTICE_MENTION_BRIDGE = "chat_mention_bridge"  # a mention in a chat bridged to a group, whose members read it there

GITHUB_AVATARS = "https://avatars.githubusercontent.com"  # the web's CSP img-src names this origin and no other
AVATAR_PIXELS = 96  # the size a GitHub avatar is asked at: twice the largest the web draws
FACES = 3  # members other than the reader a chat of the list shows, which the web draws when it has no image
PREVIEW_CHARS = 140  # of the last message the list shows, an ellipsis included when it is cut
PREVIEW_SOURCE = 2000  # characters of a message's text read to make its preview

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)", re.M | re.S)
_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", re.S)
_MENTION = re.compile(r"(?<![\w@./-])@([A-Za-z0-9][A-Za-z0-9-]{0,99})")
_KEYCAP = "⃣"
_JOINERS = {"‍", "︎", "️", _KEYCAP}  # zero width joiner, text and emoji variation selectors, keycap
_TAGS = range(0xE0020, 0xE0080)  # the tag characters of a subdivision flag
_KEYCAP_BASES = set("#*0123456789")


def _blanked(match: re.Match) -> str:
    return " " * len(match.group(0))


def mention_names(text: str) -> list[str]:
    """The names ``text`` mentions, lowered, each once, in the order they first appear, at most MAX_MENTIONS; code
    spans and fenced code blocks are left out."""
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
    """Why ``text`` is not one emoji a reaction may be; None when it is. An emoji is a symbol (Unicode category So),
    with what joins symbols into one (zero width joiner, variation selectors, skin tones, keycaps, the tags of a
    flag): no letters, digits alone, spaces, markup or control characters."""
    if not text or len(text) > MAX_EMOJI_CHARS:
        return f"a reaction is one emoji of 1 to {MAX_EMOJI_CHARS} characters"
    keycap = _KEYCAP in text
    if not all(_emoji_char(ch, keycap) for ch in text):
        return f"{text!r} is not an emoji"
    if not any(unicodedata.category(ch) == "So" for ch in text) and not keycap:
        return f"{text!r} is not an emoji"
    return None


def status_reaction(state: str, *, lost: bool = False) -> tuple[str | None, tuple[str, ...]] | None:
    """(the emoji to put, the emoji to take off) for a run of an agent moving to ``state``; None when the state puts
    none. A run ``lost`` on its last attempt (failed, its cause LOST_CAUSE) only takes EYES off: it puts nothing."""
    if lost and state == "failed":
        return None, (EYES,)
    emoji = STATUS_REACTIONS.get(state)
    if emoji is None:
        return None
    return emoji, (() if emoji == EYES else (EYES,))


def chat_link(chat_id: int, message_id: int | None = None) -> str:
    """The web page of a chat, as a notice links to it, at one message when given."""
    return f"/chats/{chat_id}" if message_id is None else f"/chats/{chat_id}?message={message_id}"


# Faces and previews


def image_url(chat_id: int, sha256: str | None) -> str | None:
    """Where a member reads the image of chat ``chat_id`` whose SHA-256 is ``sha256``, a part of it in the URL so that a
    browser keeps it until it changes; None for a chat without one."""
    return None if sha256 is None else route("chats", chat_id, "image", v=sha256[:16])


def github_avatar(github_id: int | None) -> str | None:
    """The avatar of GitHub account ``github_id``; None for a login that never signed in, whose account is unknown."""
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
    """``text`` as the list of chats shows it: one line of plain words, its markdown left out (the marks of headings,
    quotes, lists, rules, emphasis and code, a link's or an image's address, HTML tags), at most ``limit`` characters,
    the last an ellipsis when it was cut. A mention stays as written."""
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


# What names a message to read it whole (the tools chat_message and chat_thread, `evo-agents worker chat read`): its
# id, or its item in the knowledge graph (``evo_agents.hub.server.chats.service.graph``), or a thread's item for its
# thread.
MAX_ID = 2**63 - 1  # a message's id, within bigint
_ID = "[1-9][0-9]{0,18}"
READ_REF = rf"^(?:(?:plugin\.chats:message:)?{_ID}|plugin\.chats:thread:{_ID}/{_ID})$"
_READ = re.compile(rf"(?:plugin\.chats:message:)?({_ID})|plugin\.chats:thread:({_ID})/({_ID})")


def read_ref(value) -> tuple[int, int | None, bool] | None:
    """(the message ``value`` names, the chat a thread's item names or None, whether it names a thread) for an id, as
    an int or its digits, or an item of READ_REF; None for anything else, or an id past MAX_ID."""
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
