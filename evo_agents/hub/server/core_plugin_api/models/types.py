"""The types of the API of core plugins and its errors, among them the handles only the API makes (``Plugin``,
``Session``, ``Member``; ``service.handles`` keeps the ones it made). A plugin imports the package, never this
module."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypedDict

from fastapi import HTTPException


class Refused(HTTPException):
    """What the hub refuses, with the status and the words the web route that does the same answers: in a route of
    the plugin it is that response; elsewhere the plugin tells its user ``detail``."""


class UnsupportedApi(RuntimeError):  # noqa: N818 (what the hub says of a plugin, as ImportError would)
    """The plugin was written for another version of the API than the one this hub serves."""


class NotACorePlugin(LookupError):  # noqa: N818
    """The module that asked is in no core plugin's package."""


@dataclass(frozen=True)
class EgressSink:
    """A sink the plugin's manifest declares (key ``egress``, API 1.6): the id a project's policy declares it by, its
    kind and the host the project's text goes to."""

    id: str
    kind: str
    host: str


@dataclass(frozen=True, eq=False)
class Plugin:
    """A core plugin, as ``plugin(__name__)`` gives it: its id, the kinds of channel its manifest contributes and, from
    API 1.6, the sinks it declares to send a project's text out through (``egress``)."""

    id: str
    kinds: tuple[str, ...]
    egress: tuple[EgressSink, ...] = ()


@dataclass(frozen=True)
class Clearance:
    """What a channel may carry, on each project's own ladder: a level, and a location (None: any location, as
    ``evo_agents.schema.policy`` reads a clearance that names none). With ``below`` (API 1.1) it carries what sits under
    them on the ladder, not at them, and on a ladder without the level or location, its lowest rung alone: Telegram's
    is ``Clearance("customer", "domestic-only", below=True)``."""

    level: str
    location: str | None = None
    below: bool = False


@dataclass(frozen=True, eq=False)
class Session:
    """A live credential of a member, from ``WebSession``, ``Caller``, ``HubAdmin`` or ``redeem_link_code``: ``web``
    for a web session, which alone links a channel (``Caller`` and ``HubAdmin`` also take a machine token). From
    ``run_session`` (API 1.3) it is the member a run of the plugin acts for, ``machine`` and without a token of its
    own (``token_id`` 0)."""

    user_id: int
    login: str
    token_id: int
    web: bool = True
    machine: bool = False


@dataclass(frozen=True, eq=False)
class Member:
    """The member a channel of the plugin speaks for, from ``find_member``, ``link_channel`` or
    ``direct_chat_member``: never a hub admin and without a token, whoever the member is."""

    user_id: int
    login: str
    plugin: str
    kind: str
    channel_id: int
    config: Mapping[str, Any]


@dataclass(frozen=True)
class PluginConfig:
    values: Mapping[str, Any]
    missing_secrets: tuple[str, ...]


@dataclass(frozen=True)
class DirectChat:
    chat_id: int
    made: bool


@dataclass(frozen=True)
class SentMessage:
    id: int
    seq: int
    thread_root_id: int | None


@dataclass(frozen=True)
class ChatMessage:
    id: int
    chat_id: int
    seq: int
    thread_root_id: int | None
    author_kind: Literal["person", "agent", "hub", "guest"]
    author: str | None
    body: str
    run_id: int | None
    created_at: datetime


@dataclass(frozen=True)
class DecisionAnswer:
    decision_id: int
    option: str | None
    option_label: str | None
    run_id: int
    inbox_run: int


@dataclass(frozen=True)
class ProposalAnswer:
    proposal_id: int
    action: str
    state: str


@dataclass(frozen=True)
class NotificationRef:
    id: int
    kind: str
    project: str | None
    decision_id: int | None
    proposal_id: int | None


@dataclass(frozen=True)
class AgentRef:
    handle: str
    name: str
    project: str


@dataclass(frozen=True)
class LinkedChannel:
    """A member's channel of a kind as the hub keeps it (API 1.1)."""

    config: Mapping[str, Any]
    linked_at: datetime
    enabled: bool
    disabled_reason: str | None


@dataclass(frozen=True)
class Unlinked:
    """What a hub admin's unlink of a member's channel did (API 1.1)."""

    login: str
    unlinked: bool


@dataclass(frozen=True)
class LinkCode:
    code: str
    expires_at: datetime


@dataclass(frozen=True)
class Bridge:
    """A group chat of the hub bridged to a group of the plugin's channel (API 1.5)."""

    id: int
    chat_id: int
    kind: str
    external_id: str
    config: Mapping[str, Any]
    state: Mapping[str, Any]


@dataclass(frozen=True)
class BridgeFile:
    """A file a member attached to a message of a bridged chat (API 1.5): ``bridge_file`` reads its bytes. Never a
    run's output or a file a tool read."""

    id: int
    name: str
    media_type: str
    size: int


@dataclass(frozen=True)
class BridgeMention:
    """A member of the hub's chats that a message names after an @ (API 1.14). ``handed``: the message is an agent's
    that hands this agent work, taken or refused, so it speaks to that agent and not to the people of the group."""

    name: str
    kind: Literal["person", "agent"]
    handed: bool = False


@dataclass(frozen=True)
class BridgeMessage:
    """A message of a bridged chat as its group may read it (API 1.5): the text redacted, with the files its author
    attached to it (``files``), never a run's outputs, and whom it names (``mentions``, API 1.14)."""

    id: int
    chat_id: int
    bridge_id: int
    thread_root_id: int | None
    author_kind: Literal["person", "agent", "hub", "guest"]
    author: str | None
    body: str
    run_id: int | None
    via: str | None
    reply_to: str | None
    link: str
    created_at: datetime
    files: tuple[BridgeFile, ...] = ()
    mentions: tuple[BridgeMention, ...] = ()


class _KgSourceItems(TypedDict):
    items: list
    identifiers: list


class KgSourceAnswer(_KgSourceItems, total=False):
    """What a source of the knowledge graph answers a build (``evo_agents.hub.kg.sources.plugins``)."""

    cursor: dict


@dataclass(frozen=True)
class ProjectRef:
    """A project as a caller reaches it: its id, its name, and the caller's role and highest level there (None for a
    hub admin without a grant)."""

    id: int
    name: str
    role: str | None
    max_level: str | None = None


@dataclass(frozen=True)
class UserRef:
    id: int
    login: str
    created_at: datetime
    last_seen_at: datetime | None


@dataclass(frozen=True)
class RunRef:
    id: int
    project: str
    kind: str | None
    state: str
    title: str | None
    plan_id: str | None
    step_key: str | None
    dispatched_by: str | None
    queued_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class GrantRef:
    login: str
    user_id: int
    role: str
    max_level: str
    granted_at: datetime


@dataclass(frozen=True)
class PlanRef:
    plan_id: str
    area: str | None
    revision: int
    status: str | None
    title: str | None
    label: Mapping[str, Any]
    updated_at: datetime


@dataclass(frozen=True)
class StepRef:
    plan_id: str
    key: str
    index: int
    title: str | None
    status: str | None
    depends_on: tuple[str, ...]
    data: Mapping[str, Any]


@dataclass(frozen=True)
class DecisionRef:
    id: int
    run_id: int | None
    plan_id: str | None
    step_key: str | None
    category: str | None
    question: str
    state: str
    answer_option: str | None
    asked_at: datetime
    answered_at: datetime | None


@dataclass(frozen=True)
class SignalValue:
    id: int
    key: str
    value: float | None
    text: str | None
    source: str | None
    tenant: str | None
    measured_at: datetime
    label: Mapping[str, Any]


@dataclass(frozen=True)
class GoalRef:
    id: int
    code: str
    alias: str | None
    revision: int
    statement: str
    metric: Mapping[str, Any] | None
    metric_text: str
    deadline: Any
    status: str
    owner: str | None


@dataclass(frozen=True)
class ClaimRef:
    id: int
    canvas_id: int
    number: int
    cell: str
    text: str
    status: str
    confidence: str | None
    rev: int
    label: Mapping[str, Any]
    updated_at: datetime


@dataclass(frozen=True)
class TaskRef:
    id: int
    number: int
    type: str
    title: str
    status: str
    priority: str | None
    due_on: Any
    sprint_id: int | None
    parent_id: int | None
    label: Mapping[str, Any]
    updated_at: datetime


@dataclass(frozen=True)
class SprintRef:
    id: int
    name: str
    goal: str | None
    state: str
    starts_on: Any
    ends_on: Any


@dataclass(frozen=True)
class TaskLinkRef:
    task_id: int
    kind: str
    srs_item_id: int | None
    plan_id: str | None
    step_id: str | None
    run_id: int | None
    url: str | None


@dataclass(frozen=True)
class SrsItemRef:
    id: int
    document: str
    key: str
    kind: str
    code: str | None
    created_in: int | None
    retired_in: int | None


@dataclass(frozen=True)
class SrsVersionRef:
    document: str
    number: int
    state: str
    summary: str | None
    created_at: datetime
    decided_at: datetime | None


@dataclass(frozen=True)
class AgentTypeRef:
    """An agent type of the plugin as a project enabled it."""

    name: str
    handle: str
    profile_id: int
    enabled: bool


@dataclass(frozen=True)
class ChatRunRef:
    """The chat run a tool or a job of the plugin is called in: its chat, the thread it answers in and the member at
    the origin of the chain, whom it acts for."""

    run_id: int
    chat_id: int
    root_id: int
    profile_id: int
    dispatcher_id: int
    dispatcher: str


@dataclass(frozen=True)
class TaskHanded:
    """What ``hand_task`` did: the task run it queued, or why it queued none."""

    run_id: int | None
    refused: str | None


@dataclass(frozen=True)
class SignalPushed:
    """What ``push_signal`` did with a value: stored it, found it stored already, or refused it, with why."""

    stored: bool
    duplicate: bool
    refused: str | None


@dataclass(frozen=True)
class Invite:
    id: int
    token: str
    url: str | None
    expires_at: datetime


@dataclass(frozen=True)
class ProjectConfig:
    """The plugin's effective config in one project that enables it."""

    project: str
    values: Mapping[str, Any]
    version: int | None
    missing_secrets: tuple[str, ...] = ()
