"""The notification settings of a member: the notices they turned off, the tier of each kind of notification for push
and on each chat channel, the projects their chat channels leave out, whether they watch all, quiet hours and the
channels they hold, the time zone, the time of the summary push, the times of the chat channels' digests and whether
notices of one piece of work are gathered (GET and PUT /v1/me/notification-settings)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.models import PROJECT_NAME
from evo_agents.hub.server.notifications.models import (
    MAX_CHANNEL_CHOICES,
    NOTIFICATION_KIND,
    ChannelTier,
    ChannelTierChoice,
    once_each,
)
from evo_agents.hub.tables.areas.push import (
    DEFAULT_DIGEST_TIMES,
    MAX_DIGEST_TIMES,
    MAX_QUIET_CHANNELS,
    PUSH,
    TIERS,
    WATCHES,
)
from evo_agents.plugins.manifest import CHANNEL_KIND


class NoticeSetting(BaseModel):
    kind: Literal[runs.MUTABLE_NOTICE_KINDS] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="a kind of notice a member may turn off"
    )
    on: bool = Field(description="false: the member gets no notice of this kind, on any channel")


HIDE_DETAILS = (
    "push notifications carry only the kind of thing, the project and the link, as on a locked screen anyone may read"
)
TIER = (
    "interrupt: pushed to the member's devices; brief: only in Today and the Inbox; off: in the Inbox alone. The "
    "Inbox, the bell and the channels get every notification whatever its tier"
)
DEFAULT_TIER = (
    "false: the hub's default, interrupt for a decision asked of the member, a run_failed of a run they dispatched "
    "(not one the Curator's night shift queued), a release that went wrong and merge_paused, and brief for every "
    "other; a tier the member chose holds for every notification of the kind"
)
KIND = "a kind of notification: decision, proposal or a notice's, a core plugin's included"
WATCH = (
    "mine: a notification sent to the member only as a watcher of the work (details.audience watcher) reaches the "
    "Inbox alone; all: it goes as any other"
)
MAX_PROJECT_CHOICES = 500  # projects one PUT turns on or off for the chat channels
DIGEST_TIMES = (
    "the local times (HH:MM, in the member's time zone) at which each chat channel gets one message, its digest, of "
    "what waited there at the digest tier; none waited, no message"
)
SKIP_WEEKEND = "no digest on a Saturday or a Sunday: what waits goes into Monday's first"
COALESCE = (
    "the notices due at once on a chat channel that name the same piece of work (details.group, the code of a "
    "deliverable say) within 10 minutes go out as one message, 10 minutes after the first; false: each at once"
)
QUIET_CHANNELS = f"the channels the quiet hours hold: {PUSH} for the member's devices, or a kind of chat channel"
TimeOfDay = Annotated[str, Field(pattern=curator.TIME_OF_DAY)]
ChannelName = Annotated[str, Field(pattern=CHANNEL_KIND)]


class TierSetting(BaseModel):
    kind: str = Field(description=KIND)
    tier: Literal[TIERS] = Field(description=TIER)  # pyright: ignore[reportInvalidTypeForm]
    chosen: bool = Field(description=DEFAULT_TIER)


class TierChoice(BaseModel):
    kind: str = Field(pattern=NOTIFICATION_KIND, description=KIND)
    tier: Literal[TIERS] | None = Field(  # pyright: ignore[reportInvalidTypeForm]
        description=f"{TIER}; null: back to the hub's default"
    )


class ChannelProject(BaseModel):
    project: str = Field(pattern=PROJECT_NAME, description="a project the member holds a grant on")
    on: bool = Field(
        description="false: its notifications reach none of the member's chat channels (the Inbox keeps them)"
    )


class NoticeKindCount(BaseModel):
    kind: str = Field(description=KIND)
    count: int = Field(description="notifications of the kind the member got in the last 10 days")


class QuietHours(BaseModel):
    start: str = Field(pattern=curator.TIME_OF_DAY, description="HH:MM, 24 hours, in the member's time zone")
    end: str = Field(
        pattern=curator.TIME_OF_DAY,
        description="HH:MM, 24 hours; the quiet hours run past midnight when it is not after start",
    )

    @model_validator(mode="after")
    def _not_empty(self):
        if self.start == self.end:
            raise ValueError("quiet hours end at another time than they start")
        return self


class NotificationSettings(BaseModel):
    notices: list[NoticeSetting] = Field(description="each kind of notice a member may turn off, and whether it is on")
    hide_details: bool = Field(False, description=HIDE_DETAILS)
    tiers: list[TierSetting] = Field(description="each kind of notification and its tier")
    quiet_hours: QuietHours | None = Field(
        description="when an interrupt waits to be pushed until they end, a decision's too; null: none"
    )
    time_zone: str = Field(description="the IANA time zone of the quiet hours and digest_at")
    time_zone_chosen: bool = Field(description="false: the hub's time zone, EVO_HUB_WEB_TIME_ZONE")
    digest_at: str = Field(description="the local time of the summary push, HH:MM")
    channel_tiers: list[ChannelTier] = Field(
        default_factory=list,
        description="each kind of notification on each chat channel the member linked, with its tier: the member's "
        "choice, else (chosen false) the hub's suggestion, which a project's default may change for its notifications",
    )
    channel_projects: list[ChannelProject] = Field(
        default_factory=list,
        description="each project the member holds a grant on, and whether its notifications reach their chat channels",
    )
    watch: Literal[WATCHES] = Field("mine", description=WATCH)  # pyright: ignore[reportInvalidTypeForm]
    recent_counts: list[NoticeKindCount] = Field(
        default_factory=list, description="the kinds of notification the member got in the last 10 days, most first"
    )
    digest_times: list[str] = Field(
        default_factory=lambda: list(DEFAULT_DIGEST_TIMES), description=f"{DIGEST_TIMES}; earliest first"
    )
    digest_times_chosen: bool = Field(False, description="false: the hub's times")
    digest_skip_weekend: bool = Field(True, description=SKIP_WEEKEND)
    coalesce: bool = Field(True, description=COALESCE)
    quiet_channels: list[str] = Field(
        default_factory=lambda: [PUSH],
        description=f"{QUIET_CHANNELS}; until the member chooses, push and every kind of chat channel the hub sends",
    )
    quiet_channels_chosen: bool = Field(False, description="false: every channel")


class NotificationSettingsIn(BaseModel):
    notices: list[NoticeSetting] = Field(
        default_factory=list,
        max_length=len(runs.MUTABLE_NOTICE_KINDS),
        description="the kinds to set; the others stay",
    )
    hide_details: bool | None = Field(None, description=f"{HIDE_DETAILS}; unchanged when left out")
    tiers: list[TierChoice] = Field(
        default_factory=list, max_length=MAX_CHANNEL_CHOICES, description="the kinds to set; the others stay"
    )
    quiet_hours: QuietHours | None = Field(None, description="null: none; unchanged when left out")
    time_zone: str | None = Field(
        None,
        max_length=curator.MAX_TIME_ZONE_CHARS,
        pattern=curator.TIME_ZONE,
        description="an IANA name such as Asia/Tokyo; null: the hub's; unchanged when left out",
    )
    digest_at: str | None = Field(
        None, pattern=curator.TIME_OF_DAY, description="HH:MM; null: the hub's default; unchanged when left out"
    )
    channel_tiers: list[ChannelTierChoice] = Field(
        default_factory=list,
        max_length=MAX_CHANNEL_CHOICES,
        description="the kinds to set on each chat channel; the others stay",
    )
    channel_projects: list[ChannelProject] = Field(
        default_factory=list, max_length=MAX_PROJECT_CHOICES, description="the projects to set; the others stay"
    )
    watch: Literal[WATCHES] | None = Field(  # pyright: ignore[reportInvalidTypeForm]
        None, description=f"{WATCH}; unchanged when left out"
    )
    digest_times: list[TimeOfDay] | None = Field(
        None,
        min_length=1,
        max_length=MAX_DIGEST_TIMES,
        description=f"{DIGEST_TIMES}; null: the hub's ({', '.join(DEFAULT_DIGEST_TIMES)}); unchanged when left out",
    )
    digest_skip_weekend: bool | None = Field(None, description=f"{SKIP_WEEKEND}; unchanged when left out")
    coalesce: bool | None = Field(None, description=f"{COALESCE}; unchanged when left out")
    quiet_channels: list[ChannelName] | None = Field(
        None,
        max_length=MAX_QUIET_CHANNELS,
        description=f"{QUIET_CHANNELS}; [] for none; null: every channel; unchanged when left out",
    )

    @field_validator("digest_times", "quiet_channels")
    @classmethod
    def _each_once(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("name each time or channel once")
        return value

    @field_validator("notices")
    @classmethod
    def _once(cls, value: list[NoticeSetting]) -> list[NoticeSetting]:
        if len({setting.kind for setting in value}) != len(value):
            raise ValueError("name each kind of notice once")
        return value

    @field_validator("tiers")
    @classmethod
    def _tier_once(cls, value: list[TierChoice]) -> list[TierChoice]:
        if len({choice.kind for choice in value}) != len(value):
            raise ValueError("name each kind of notification once")
        return value

    @field_validator("channel_tiers")
    @classmethod
    def _channel_tier_once(cls, value: list[ChannelTierChoice]) -> list[ChannelTierChoice]:
        return once_each(value)

    @field_validator("channel_projects")
    @classmethod
    def _project_once(cls, value: list[ChannelProject]) -> list[ChannelProject]:
        if len({choice.project for choice in value}) != len(value):
            raise ValueError("name each project once")
        return value

    @model_validator(mode="after")
    def _something(self):
        named = self.model_fields_set & {"quiet_hours", "time_zone", "digest_at", "digest_times", "quiet_channels"}
        lists = self.notices or self.tiers or self.channel_tiers or self.channel_projects
        flags = (self.hide_details, self.watch, self.digest_skip_weekend, self.coalesce)
        if not (lists or named or any(flag is not None for flag in flags)):
            raise ValueError(
                "set notices, hide_details, tiers, quiet_hours, time_zone, digest_at, channel_tiers, channel_projects, "
                "watch, digest_times, digest_skip_weekend, coalesce or quiet_channels"
            )
        return self

    def preferences(self) -> dict:
        """The columns of notification_preferences this body sets (``push_tiers.set_preferences``)."""
        values: dict = {}
        if self.hide_details is not None:
            values["hide_details"] = self.hide_details
        if self.tiers:
            values["tiers"] = {choice.kind: choice.tier for choice in self.tiers}
        if "quiet_hours" in self.model_fields_set:
            quiet = self.quiet_hours
            values["quiet_start"], values["quiet_end"] = (quiet.start, quiet.end) if quiet else (None, None)
        for name in ("time_zone", "digest_at"):
            if name in self.model_fields_set:
                values[name] = getattr(self, name)
        if self.watch is not None:
            values["watch"] = self.watch
        if "digest_times" in self.model_fields_set:
            values["digest_times"] = sorted(self.digest_times) if self.digest_times is not None else None
        if self.digest_skip_weekend is not None:
            values["digest_skip_weekend"] = self.digest_skip_weekend
        if self.coalesce is not None:
            values["coalesce_notices"] = self.coalesce
        if "quiet_channels" in self.model_fields_set:
            values["quiet_channels"] = list(self.quiet_channels) if self.quiet_channels is not None else None
        return values

    def shown(self) -> str:
        """What the audit row says of this body."""
        chosen = [f"{setting.kind}={'on' if setting.on else 'off'}" for setting in self.notices]
        if self.hide_details is not None:
            chosen.append(f"hide_details={'on' if self.hide_details else 'off'}")
        chosen += [f"tier:{choice.kind}={choice.tier or 'default'}" for choice in self.tiers]
        if "quiet_hours" in self.model_fields_set:
            quiet = self.quiet_hours
            chosen.append(f"quiet_hours={quiet.start}-{quiet.end}" if quiet else "quiet_hours=none")
        for name in ("time_zone", "digest_at"):
            if name in self.model_fields_set:
                chosen.append(f"{name}={getattr(self, name) or 'default'}")
        chosen += [f"channel:{c.channel}:{c.kind}={c.tier or 'default'}" for c in self.channel_tiers]
        chosen += [f"project:{c.project}={'on' if c.on else 'off'}" for c in self.channel_projects]
        if self.watch is not None:
            chosen.append(f"watch={self.watch}")
        if "digest_times" in self.model_fields_set:
            chosen.append(f"digest_times={','.join(sorted(self.digest_times)) if self.digest_times else 'default'}")
        for name, value in (("digest_skip_weekend", self.digest_skip_weekend), ("coalesce", self.coalesce)):
            if value is not None:
                chosen.append(f"{name}={'on' if value else 'off'}")
        if "quiet_channels" in self.model_fields_set:
            quiet = self.quiet_channels
            chosen.append(f"quiet_channels={'default' if quiet is None else ','.join(quiet) or 'none'}")
        return " ".join(chosen)
