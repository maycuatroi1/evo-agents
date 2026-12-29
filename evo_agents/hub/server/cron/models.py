"""The bodies of the cron jobs of a project (``cron.routes``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.tables.areas.cron import KINDS, NAME_PATTERN, OFFER_STATES

REVISION_CONFLICT = "revision_conflict"
Kind = Literal["agent", "plan", "command"]
assert set(KINDS) == {"agent", "plan", "command"}
OfferState = Literal["open", "created", "dismissed", "expired"]
assert set(OFFER_STATES) == {"open", "created", "dismissed", "expired"}


class CronFireOut(BaseModel):
    id: int
    scheduled_for: datetime = Field(description="the minute it was due; for run now, the moment it was pressed")
    manual: bool = Field(description="someone pressed run now, or its webhook fired it")
    hook: bool = Field(False, description="its signed inbound webhook fired it")
    actor: str | None = Field(description="who pressed run now; null for a fire of the schedule or of the webhook")
    outcome: Literal["started", "busy", "missed", "refused", "quiet"] | None = Field(
        description="started a run; busy: the run of a fire before was still queued or running; missed: the hub was "
        "down at its minute; refused, with the reason; quiet: its run ended with NO_REPLY and posted nothing; null "
        "until the hub handled it"
    )
    reason: str | None
    run_id: int | None = Field(description="the run it started")
    created_at: datetime
    handled_at: datetime | None


class CronSlotOut(BaseModel):
    """The first minute of the job's current schedule in the last 24 hours that the hub holds no scheduled fire for."""

    state: Literal["unrecorded", "none", "unknown"] = Field(
        description="unrecorded: such a minute exists, in slot; none: every minute since `since` has a scheduled "
        "fire; unknown: the hub cannot tell, see unknown_reason"
    )
    slot: datetime | None = Field(description="state unrecorded: the first such minute, in UTC")
    since: datetime | None = Field(
        description="the minutes read are after this: the latest of the job's creation, last change, last resume, "
        "last scheduled fire and 24 hours before the read; null when unknown"
    )
    read_at: datetime = Field(description="when the hub read it; minutes from the read's own minute on are not read")
    unknown_reason: Literal["paused", "archived", "random", "unreadable"] | None = Field(
        None,
        description="paused: the job is paused; archived: its project is archived; random: its cron has an R field, "
        "drawn anew at each read; unreadable: the hub cannot read its cron or time zone",
    )


class CronJobOut(BaseModel):
    project: str
    name: str
    cron: str = Field(description="five fields: minute, hour, day of month, month, day of week")
    timezone: str = Field(description="the IANA time zone its cron reads in")
    kind: Kind = Field(description="agent: a message to an agent in a new thread; plan: a plan run; command: a shell")
    agent: str | None = Field(description="kind agent: the handle of the agent it messages")
    chat_id: int | None = Field(description="kind agent: the chat of its threads; null: the owner's direct chat")
    prompt: str | None = Field(description="kind agent: the message")
    plan: str | None = Field(description="kind plan: the plan it runs")
    command: str | None = Field(description="kind command: the shell command line")
    repo: str | None = Field(description="kind command: the repo it runs in; null: an empty directory")
    timeout_minutes: int | None = Field(description="kind command: how long it may run")
    owner: str = Field(description="the login of who made it: its runs run as them")
    revision: int
    paused: bool
    paused_at: datetime | None
    paused_by: str | None = Field(description="who paused it; null when the hub did, or it runs")
    paused_reason: str | None
    next_fire_at: datetime | None = Field(description="its next minute, in UTC; null while paused")
    last_fire: CronFireOut | None
    unrecorded_slot: CronSlotOut | None = Field(
        None,
        description="the first minute of its current schedule in the last 24 hours with no scheduled fire recorded; "
        "run now and webhook fires do not fill a minute. It does not say why, nor that a run or worker failed",
    )
    cost_24h_usd: float = Field(description="what the runs of its fires cost in the last 24 hours")
    hook: bool = Field(False, description="kind agent: its signed inbound webhook is on")
    can_change: bool = Field(description="the caller may change what it starts: its owner, holding writer")
    can_manage: bool = Field(description="the caller may pause, resume, fire and delete it: its owner, or an admin")
    created_at: datetime
    updated_at: datetime
    updated_by: str | None


class CronJobWritten(CronJobOut):
    created: bool
    changed: bool = Field(description="false when the hub held exactly this: no revision was added")


class CronJobPut(BaseModel):
    cron: str = Field(description="five fields: minute, hour, day of month, month, day of week")
    timezone: str = Field("UTC", description="an IANA time zone, such as Asia/Ho_Chi_Minh")
    kind: Kind
    agent: str | None = Field(None, description="kind agent: the handle of an agent of the project")
    chat_id: int | None = Field(None, description="kind agent: a chat of yours; none: your direct chat with the agent")
    prompt: str | None = Field(None, description="kind agent: the message")
    plan: str | None = Field(None, description="kind plan: a plan of the project")
    command: str | None = Field(None, description="kind command: the shell command line")
    repo: str | None = Field(None, description="kind command: a repo of the project; none: an empty directory")
    timeout_minutes: int | None = Field(None, description="kind command: 1 to 240 minutes (30)")
    if_revision: int | None = Field(
        None, ge=0, description="the revision it is at now; none or 0 creates it, and is 409 when it exists"
    )


class CronJobPause(BaseModel):
    reason: str | None = Field(None, max_length=500, description="why, shown with the pause")


class CronJobDeleted(BaseModel):
    project: str
    deleted: str


class CronHookSecret(BaseModel):
    """The job's inbound webhook, with its secret: the hub shows the secret this once and keeps it sealed."""

    project: str
    name: str
    path: str = Field(description="the path a sender posts to, under the hub's URL; it does not change on rotation")
    url: str | None = Field(description="the full URL, when the hub knows its public URL")
    secret: str = Field(description="the HMAC-SHA256 key that signs each delivery; shown once")
    rotated: bool = Field(description="the webhook was on already: this secret replaces the one before")


class CronHookFired(BaseModel):
    """A delivery the webhook took: the fire it added, which the hub handles at its next pass as any fire."""

    fire_id: int
    scheduled_for: datetime


class CronJobConflict(ErrorBody):
    current: CronJobOut | None = Field(None, description="the job as the hub holds it")


class CronCreateIn(BaseModel):
    """The job an agent asks for, of kind agent: the agent is the run's own, its threads go in the run's chat."""

    name: str = Field(min_length=1, max_length=63, pattern=NAME_PATTERN, description="the job's name in the project")
    cron: str = Field(min_length=1, max_length=200, description="five fields: minute, hour, day of month, month, day")
    timezone: str = Field("UTC", min_length=1, max_length=64, description="the IANA time zone its cron reads in")
    prompt: str = Field(min_length=1, max_length=20_000, description="what the agent is told at each fire")


class CronCreated(BaseModel):
    """What the agent's request did: the job made at once (``created``) or offered in the thread (``open``)."""

    state: Literal["created", "open"] = Field(
        description="created: the job exists, owned by the run's dispatcher; open: an offer waits in the thread for "
        "a writer to press Create"
    )
    offer_id: int
    project: str
    name: str
    message_id: int | None = Field(description="the card's message in the thread")
    next_fires: list[datetime] = Field(description="the next three fires, in UTC")
    expires_at: datetime | None = Field(description="when an open offer lapses; null once created")


class CronCard(BaseModel):
    """The card of a cron job an agent made or offered, under the hub's message in the thread."""

    offer_id: int
    state: OfferState = Field(
        description="open: proposed, waiting for Create; created: the job exists; dismissed; expired: open past "
        "expires_at"
    )
    project: str
    name: str
    cron: str
    timezone: str
    prompt: str = Field(description="the prompt as the agent wrote it, shown verbatim; an offer never changes")
    agent: str | None = Field(description="the handle of the agent the job messages")
    job: bool = Field(description="the job exists still (created and not deleted since)")
    owner: str | None = Field(description="the job's owner, whose grant its runs use; null before it exists")
    paused: bool = Field(description="the job is paused")
    revision: int | None = Field(description="the job's revision; null before it exists")
    next_fires: list[datetime] = Field(description="the next three fires in UTC; empty for a paused job")
    expires_at: datetime
    decided_by: str | None = Field(description="who pressed Create or Dismiss; null for a job made at once")
    can_create: bool = Field(description="an open offer the reader may turn into the job: a writer of the project")
    can_manage: bool = Field(description="the reader may pause, edit or delete the job")


class CronOfferDismiss(BaseModel):
    job: str | None = Field(
        None,
        min_length=1,
        max_length=63,
        pattern=NAME_PATTERN,
        description="the job the reader made from the offer through Edit instead, which the card then links to",
    )
