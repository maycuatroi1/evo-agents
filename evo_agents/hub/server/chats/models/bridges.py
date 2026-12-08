"""Bridges of group and direct chats to groups of a core plugin's channel (``chats.service.bridges``): the bodies of
the code route, the texts of the refusals and the form of an external id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from evo_agents.hub import chats
from evo_agents.hub.server.errors import ErrorBody

REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}
KIND_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"
MAX_EXTERNAL_CHARS = 200
UNLINKED_VIA = ("web", "cli", "bot", "admin")
READS, WRITES = "chats:read", "chats:write"
BRIDGED_KINDS = (chats.GROUP, chats.WORK, chats.DIRECT)
NOT_BRIDGED = "chat {chat} is a {kind} chat: only a group chat or a direct chat is bridged"
FROM_SESSION = (
    "a chat is bridged from a web session only, so a token that leaked cannot bridge one to a group of its own: sign "
    "in on the web and make the code there"
)
NOT_ADMIN = "bridging chat {chat} needs the admin role on every project of its agents: {names}"
NOT_DIRECT_PERSON = "direct chat {chat} is bridged, and its bridges changed, by the person of the chat alone"
UNKNOWN_KIND = "no core plugin of this hub contributes a channel of kind {kind!r}"
NOT_GRANTED = (
    "project {project} does not enable plugin {plugin} with chats:read and chats:write, which a bridge of kind {kind} "
    "needs: an admin of the project enables and grants it"
)
GROUP_TAKEN = "that group is bridged to a chat already: unbridge it there first"
NO_BRIDGE = "chat {chat} has no bridge {bridge}"
BRIDGE_STATES = ("active", "paused")
BOT_TURNS_KEY = "bot_turns"
MAX_BOT_TURNS = 1000
NOT_BRIDGE_ADMIN = "changing a bridge of chat {chat} needs the admin role on every project of its agents: {names}"


class ChatBridgeCodeIn(BaseModel):
    kind: str = Field(pattern=KIND_PATTERN, description="the kind of channel of the group, as a core plugin names it")


class ChatBridgeChange(BaseModel):
    """What PATCH /v1/chats/{id}/bridges/{bridge_id} changes of a bridge; a field left out stays as it is."""

    state: Literal["active", "paused"] | None = Field(
        None, description="paused: nothing of the chat goes out to the group; active: it goes out again"
    )
    bot_turns: int | None = Field(
        None,
        ge=0,
        le=MAX_BOT_TURNS,
        description="the turns of bots one thread of the group takes after a person last wrote there; 0: no bound",
    )


class ChatBridgeCode(BaseModel):
    code: str = Field(description="the one-time code the group's plugin takes, shown once")
    kind: str
    expires_at: datetime = Field(description="ten minutes after it was made")


def external_id(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("an external id is a string or an integer")
    text = str(value)
    if not 1 <= len(text) <= MAX_EXTERNAL_CHARS:
        raise ValueError(f"an external id has 1 to {MAX_EXTERNAL_CHARS} characters")
    return text
