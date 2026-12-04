"""What the hub keeps of the Telegram channel's model for itself: the one-time link codes of members' channels
(``evo_agents.hub.server.notifications.service.member_channels``, schema 0063), what may reach a channel outside the hub
(``restricted``, ``restricted_for``), the words of a minimal message (``what_waits``), and the absolute URL of a page a
notification links to (``web_url``). Pure functions on the standard library.

The rest of the model, the bot's commands, the data of its buttons and the messages it sends, is the core plugin
telegram's (``evo_core_plugins.telegram.model`` of the distribution evo-agents-core-plugins, which
deploy/hub/core-plugins.txt pins), which reaches the hub through the API of core plugins
(``evo_agents.hub.server.core_plugin_api``) alone; ``docs/notifications.md`` has the design.

A link code is LINK_CODE_CHARS characters of ``A-Z``, ``a-z``, ``0-9``, ``_`` and ``-`` (what a Telegram start
parameter allows), which lives LINK_SECONDS; the hub keeps only its SHA-256 (``code_hash``).

A project is restricted when its hub sink is cleared at or above the level ``customer`` or the location
``domestic-only`` on the project's own ladder, as ``evo_agents.schema.policy`` reads a clearance (``restricted``), and it
fails closed: a level or location the ladder lacks, a clearance without a level, a ladder without the rung, or no hub
sink at all is restricted too. A restricted project gets messages with its name, the kind of thing that waits and the
link, nothing else (``what_waits`` names the kind). ``restricted_for`` reads a channel of any clearance the same way.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Mapping, Sequence

LINK_SECONDS = 600  # a link code lives 10 minutes
LINK_CODE_CHARS = 32
LINK_CODE = re.compile(r"[A-Za-z0-9_-]{32}")
RESTRICTED_LEVEL = "customer"  # a hub sink cleared this high or higher, or for this location or a stricter one,
RESTRICTED_LOCATION = "domestic-only"  # gets minimal messages

NOTICE_WORDS = {  # as the web's Inbox names them
    "push_default_branch": "Pushed to a default branch",
    "merge_default_branch": "Merged into a default branch",
    "plan_finished": "Plan finished",
    "run_failed": "Run failed",
    "curator_brief": "Morning brief",
    "curator_paused": "Night shift paused",
    "author_waiting": "An author run waits for your reply",
    "builder_proposal": "A change of @builder waits for your approval",
    "canvas_baseline": "A baseline of a Lean Canvas waits for your review",
    "srs_review": "A version of an SRS document waits for your review",
    "srs_reviewed": "A review of your SRS version",
    "srs_comment": "A comment on an SRS document",
    "merge_paused": "Merge queue paused",
    "release": "Daily release",
    "pm_daily": "Daily digest of the project",
    "pm_escalation": "A blocked task to escalate",
    "run_outputs": "Files from a run",
    "loop_paused": "The Loop of a project stopped",
    "goal_review": "The goals of a project wait for their monthly review",
    "loop_brief": "The Loop's morning brief",
    "opportunity_window": "The window of an opportunity closes",
    "market_install_request": "A project asks for a plugin of the market",
    "market_license_expiring": "The licence of a paid plugin ends soon",
    "plugin_notice": "A notice from a plugin",
    "browser_needs_login": "A browser identity waits for a new login",
    "worker_doctor": "A shared worker's doctor found something high",
    "today": "Today on the hub",
    "channel_digest": "Digest of your notifications",
}


def new_code() -> str:
    """A link code: 32 characters of base64url, 192 random bits."""
    return secrets.token_urlsafe(24)


def code_hash(code: str) -> str:
    """What the hub keeps of a link code: its SHA-256 in hex."""
    return hashlib.sha256(code.encode()).hexdigest()


def _rank(ladder: Sequence[str], name) -> int | None:
    return ladder.index(name) if isinstance(name, str) and name in ladder else None


def _mark(ladder: Sequence[str], name: str) -> int:
    """Where ``name`` sits on ``ladder``; on a ladder without it, the rung above the lowest (fail closed)."""
    found = _rank(ladder, name)
    return 1 if found is None else found


def restricted(clearance, levels: Sequence[str] | None, locations: Sequence[str] | None) -> bool:
    """Whether a project whose hub sink has ``clearance``, on the project's ladder of ``levels`` and ``locations``,
    gets minimal messages: cleared at or above the level customer or the location domestic-only, read as
    ``evo_agents.schema.policy`` reads a clearance (one without a location may receive any, so it sits at the top of the
    locations). It fails closed: no hub sink, no level, a level or location the ladder lacks, or a ladder without
    customer (or domestic-only) and a clearance above its lowest rung is restricted."""
    return restricted_for(clearance, levels, locations, RESTRICTED_LEVEL, RESTRICTED_LOCATION, below=True)


def _restricted_below(
    clearance: Mapping, levels: list[str], locations: list[str], level: str, location: str | None
) -> bool:
    """``restricted_for`` with ``below``: the sink must sit under ``level`` and ``location``, not at them; on a ladder
    without the rung, under the rung above its lowest."""
    sink_level = _rank(levels, clearance.get("level"))
    if sink_level is None or sink_level >= _mark(levels, level):
        return True
    named = clearance.get("location")
    sink_location = len(locations) - 1 if named is None else _rank(locations, named)
    if sink_location is None:
        return True
    return location is not None and sink_location >= _mark(locations, location)


def restricted_for(
    clearance,
    levels: Sequence[str] | None,
    locations: Sequence[str] | None,
    level: str,
    location: str | None,
    *,
    below: bool = False,
) -> bool:
    """Whether a project whose hub sink has ``clearance``, on the project's ladder of ``levels`` and ``locations``,
    is kept from a channel cleared for ``level`` and ``location``: its hub sink sits above the channel's clearance on
    the project's ladder, in level or in location. The ladder is read as ``restricted`` reads it, failing closed: no
    hub sink, a sink without a level, or a level or location (the sink's or the channel's) the ladder lacks is
    restricted. A location of None, the sink's or the channel's, sits at the top of the locations, as
    ``evo_agents.schema.policy`` reads a clearance that names none: the channel then receives any location.

    With ``below`` the channel takes what sits under its level and its location, not at them, and on a ladder that
    lacks its level or location, only the lowest rung there: ``restricted`` is the clearance customer, domestic-only,
    below. A channel's location of None still receives any location."""
    if not isinstance(clearance, Mapping):
        return True
    levels, locations = list(levels or []), list(locations or [])
    if below:
        return _restricted_below(clearance, levels, locations, level, location)
    sink_level, cleared_level = _rank(levels, clearance.get("level")), _rank(levels, level)
    if sink_level is None or cleared_level is None or sink_level > cleared_level:
        return True
    top = len(locations) - 1
    named = clearance.get("location")
    sink_location = top if named is None else _rank(locations, named)
    cleared_location = top if location is None else _rank(locations, location)
    return sink_location is None or cleared_location is None or sink_location > cleared_location


def label_kept_from(
    label,
    levels: Sequence[str] | None,
    sink_clearance,
    level: str,
    *,
    below: bool = False,
) -> bool:
    """Whether a decision labelled at level ``label``, on its project's ladder of ``levels``, is kept from a channel
    whose sink in the project (kind channel, named as the channel) has ``sink_clearance`` and whose plugin clears it for
    ``level`` (and with ``below``, for what sits under it): the label sits above the sink's level or the plugin's. A
    label is a level alone, so locations do not enter. It fails closed: no sink, a sink without a level, or a label or
    level the ladder lacks is kept from the channel; with ``below``, on a ladder that lacks ``level``, only the lowest
    rung passes."""
    levels = list(levels or [])
    rank = _rank(levels, label)
    if rank is None or not isinstance(sink_clearance, Mapping):
        return True
    sink_level = _rank(levels, sink_clearance.get("level"))
    if sink_level is None or rank > sink_level:
        return True
    if below:
        return rank >= _mark(levels, level)
    cleared = _rank(levels, level)
    return cleared is None or rank > cleared


def web_url(public_url: str | None, link: str | None) -> str | None:
    """The absolute URL of a hub page a notification links to, when the hub knows its public URL."""
    if not public_url or not link or not link.startswith("/") or link.startswith("//"):
        return None
    return public_url.rstrip("/") + link


def what_waits(kind: str, notice_kind: str | None) -> str:
    """The kind of thing a notification is, in a few words, for a minimal message."""
    if kind == "decision":
        return "A decision waits for your answer"
    if kind == "proposal":
        return "A proposal of the Curator waits for your answer"
    return NOTICE_WORDS.get(notice_kind or "", "A notice")
