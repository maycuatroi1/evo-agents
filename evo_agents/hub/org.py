"""The org chart of the hub (plan org-chart, criteria a1 to a3): a tree of units with one root, the seats people and
agent profiles hold in them, and the autonomy ceiling, a level from A0 to A5, each unit and seat may carry. Tables
org_units, org_seats and autonomy_ceilings (``evo_agents.hub.tables.areas.org``, schema 0099); the routes and the writes are
``evo_agents.hub.server.orgs.routes.org`` and ``evo_agents.hub.server.orgs.repository.chart``.

The effective ceiling of a person or an agent is the lowest level among the ceiling of their primary seat, that of
the unit holding it and those of every unit above it up to the root (``effective``), with its source: the unit or the
seat that sets it, the one nearest the seat when two set the same level. A primary seat that ended gives A0, its
source the seat itself; a person holding no seat at all counts as a member of the root. A unit or a seat without a
ceiling leaves the level to those above it; the root always has one (A5 from schema 0099 on).

Who may change what (``refusal``), without escalation: a hub admin changes everything, the root and its ceiling
included. The lead of a unit (a live seat of role lead there) creates units below it; adds, edits and ends the member
and intern seats of the unit and every seat of the units below it; and sets the ceiling of those units and seats. A
lead never sets a ceiling above their own effective level, never the ceiling of the unit they lead or of a seat of
their own, and never adds a lead to the unit they lead. Everyone else is refused, and told why.

This module holds the rules as pure functions on a ``Chart``, a snapshot of the tables; it imports nothing of the
server, so the CLI and the web contract may read its names.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime

from evo_agents.hub.autonomy import levels as autonomy_levels
from evo_agents.hub.autonomy.levels import LEVELS, Source, rank

LOWEST, HIGHEST = LEVELS[0], LEVELS[-1]
COHORT_LEVEL = "A1"  # a cohort created without a level gets this ceiling (the member's answer 3 of 2026-10-22)
ROOT_SLUG = "root"
ROOT_NAME = "Organization"
ORG, TEAM, COHORT = UNIT_KINDS = ("org", "team", "cohort")
CHILD_KINDS = (TEAM, COHORT)  # the root alone is of kind org
LEAD, MEMBER, INTERN, AGENT = ROLES = ("lead", "member", "intern", "agent")
PERSON_ROLES = (LEAD, MEMBER, INTERN)
UNIT, SEAT = SCOPES = ("unit", "seat")  # autonomy_ceilings.scope
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
SLUG = re.compile(SLUG_PATTERN[1:-1])
MAX_NAME_CHARS = 200
MAX_NOTE_CHARS = 1000


@dataclass(frozen=True)
class Unit:
    id: int
    parent_id: int | None
    slug: str
    name: str
    kind: str
    ends_on: date | None = None
    archived_at: datetime | None = None
    revision: int = 1
    ceiling: str | None = None  # the level of its newest ceiling revision; None without one
    overrides: dict[str, str] = field(default_factory=dict, hash=False)  # its class overrides, Kn: mode
    environments: tuple[str, ...] = ()  # the environments it allows; empty: no limit
    workers: tuple[str, ...] = ()  # the workers it allows; empty: no limit


@dataclass(frozen=True)
class Seat:
    id: int
    unit_id: int
    role: str
    user_id: int | None = None
    profile_id: int | None = None
    primary: bool = False
    reports_to: int | None = None  # a seat of a person
    sponsor_id: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    ended_at: datetime | None = None
    ceiling: str | None = None
    overrides: dict[str, str] = field(default_factory=dict, hash=False)
    environments: tuple[str, ...] = ()
    workers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Effective:
    level: str
    source: str  # "unit:<slug>" or "seat:<id>"


@dataclass
class Chart:
    """The org chart as the tables hold it now: units and seats by id."""

    units: dict[int, Unit]
    seats: dict[int, Seat] = field(default_factory=dict)

    @property
    def root(self) -> Unit:
        roots = [unit for unit in self.units.values() if unit.parent_id is None]
        if len(roots) != 1:
            raise ValueError(f"the org chart has {len(roots)} roots, not one")
        return roots[0]

    def unit_by_slug(self, slug: str) -> Unit | None:
        return next((unit for unit in self.units.values() if unit.slug == slug), None)

    def ancestors(self, unit_id: int) -> Iterator[Unit]:
        """The unit and every unit above it, up to the root; stops at a unit seen twice, which no write lets in."""
        seen: set[int] = set()
        current = self.units.get(unit_id)
        while current is not None and current.id not in seen:
            seen.add(current.id)
            yield current
            current = None if current.parent_id is None else self.units.get(current.parent_id)

    def is_below(self, unit_id: int, above_id: int) -> bool:
        """Whether ``unit_id`` lies strictly below ``above_id``."""
        return any(unit.id == above_id for unit in self.ancestors(unit_id) if unit.id != unit_id)

    def within(self, unit_id: int, top_id: int) -> bool:
        """Whether ``unit_id`` is ``top_id`` or lies below it."""
        return unit_id == top_id or self.is_below(unit_id, top_id)

    def children(self, unit_id: int) -> list[Unit]:
        return [unit for unit in self.units.values() if unit.parent_id == unit_id]

    def seats_of_user(self, user_id: int) -> list[Seat]:
        return [seat for seat in self.seats.values() if seat.user_id == user_id]

    def primary_seat(self, user_id: int, today: date) -> Seat | None:
        """The seat that decides the person's ceiling: their live primary seat, else the primary seat that ended last;
        None when they never held one."""
        primaries = [seat for seat in self.seats_of_user(user_id) if seat.primary]
        live = [seat for seat in primaries if not self.ended(seat, today)]
        if live:
            return live[0]
        return max(primaries, key=lambda seat: (seat.ended_at or datetime.min, seat.id), default=None)

    def ended(self, seat: Seat, today: date) -> bool:
        """Whether the seat ended: ended_at set, or its own end date or that of a cohort holding it passed."""
        if seat.ended_at is not None or (seat.ends_on is not None and seat.ends_on < today):
            return True
        return any(
            unit.kind == COHORT and unit.ends_on is not None and unit.ends_on < today
            for unit in self.ancestors(seat.unit_id)
        )

    def live_leads(self, user_id: int, today: date) -> list[int]:
        """The units the person leads: those holding a live seat of role lead of theirs."""
        return [
            seat.unit_id for seat in self.seats_of_user(user_id) if seat.role == LEAD and not self.ended(seat, today)
        ]


# The effective ceiling


def lowest(chain: Iterable[tuple[str, str | None]]) -> Effective:
    """The lowest level of ``chain``, (source, level or None) from the seat up to the root, with its source; the
    nearest of those that set the same level. A chain that sets none is A5, its source the last of it."""
    return level_of([Source(name, level) for name, level in chain])


def level_of(sources: list[Source]) -> Effective:
    """The level of the effective autonomy of ``sources`` (``autonomy_levels.effective``), with its source."""
    reached = autonomy_levels.effective(sources)
    return Effective(reached.level, reached.level_source)


def _source(name: str, holder: Unit | Seat, detail: str) -> Source:
    return Source(name, holder.ceiling, holder.overrides, holder.environments, holder.workers, detail)


def unit_sources(chart: Chart, unit_id: int) -> list[Source]:
    """The ceilings of the unit and every unit above it, nearest first."""
    return [_source(f"unit:{unit.slug}", unit, f"{unit.kind} {unit.name}") for unit in chart.ancestors(unit_id)]


def seat_sources(chart: Chart, seat: Seat, today: date) -> list[Source]:
    """The ceiling of the seat and those of its units; the seat alone at A0 once it ended."""
    if chart.ended(seat, today):
        return [Source(f"seat:{seat.id}", LOWEST, detail="the seat ended")]
    return [_source(f"seat:{seat.id}", seat, f"{seat.role} seat"), *unit_sources(chart, seat.unit_id)]


def person_sources(chart: Chart, user_id: int, today: date) -> list[Source]:
    """Sources 2 and 3 of a person: their primary seat and its units, those of the root without one."""
    seat = chart.primary_seat(user_id, today)
    if seat is None:
        return unit_sources(chart, chart.root.id)
    return seat_sources(chart, seat, today)


def profile_sources(chart: Chart, profile_id: int, today: date) -> list[Source] | None:
    """Source 5: the live seat of an agent profile and its units; None when it holds none."""
    for seat in chart.seats.values():
        if seat.profile_id == profile_id and not chart.ended(seat, today):
            return seat_sources(chart, seat, today)
    return None


def autonomy_sources(
    chart: Chart,
    user_id: int,
    today: date,
    pref: Source,
    *,
    policy: Source | None = None,
    profile: tuple[str, int] | None = None,
    shares: Iterable[tuple[int, str | None]] = (),
) -> list[Source]:
    """The seven sources of a principal's effective autonomy (``autonomy_levels.effective``), in order: their
    preference, their primary seat, its units up to the root, the project policy of the repo (when one is named), the
    seat of the agent profile (handle, id) and its units (when one is named), the credentials shared with the run (the
    (share id, level) of each share it is leased under), the instance."""
    sources = [pref, *person_sources(chart, user_id, today)]
    if policy is not None:
        sources.append(policy)
    if profile is not None:
        handle, profile_id = profile
        held = profile_sources(chart, profile_id, today)
        sources += held if held is not None else [Source(f"profile:{handle}", detail="holds no seat")]
    return [*sources, autonomy_levels.credential_source(shares), autonomy_levels.instance_source()]


def unit_effective(chart: Chart, unit_id: int) -> Effective:
    """The lowest ceiling of the unit and the units above it."""
    return level_of(unit_sources(chart, unit_id))


def seat_effective(chart: Chart, seat: Seat, today: date) -> Effective:
    """The level a seat gives: A0 once it ended, else the lowest ceiling of it and its units."""
    return level_of(seat_sources(chart, seat, today))


def effective(chart: Chart, user_id: int, today: date) -> Effective:
    """The effective ceiling of a person: that of their primary seat, A0 when it ended, the root's without one."""
    return level_of(person_sources(chart, user_id, today))


def profile_effective(chart: Chart, profile_id: int, today: date) -> Effective | None:
    """The effective ceiling of an agent profile's live seat; None when it holds none (it acts for whoever runs it)."""
    sources = profile_sources(chart, profile_id, today)
    return None if sources is None else level_of(sources)


# Seats that ended (criterion a5)


def end_day(chart: Chart, seat: Seat, today: date) -> date | None:
    """The day the seat ended: the earliest of the day of its ended_at and of the end dates, its own and those of the
    cohorts holding it, that passed; None while it is live."""
    days = [seat.ends_on] if seat.ends_on is not None and seat.ends_on < today else []
    days += [
        unit.ends_on
        for unit in chart.ancestors(seat.unit_id)
        if unit.kind == COHORT and unit.ends_on is not None and unit.ends_on < today
    ]
    if seat.ended_at is not None:
        days.append(seat.ended_at.date())
    return min(days, default=None)


def overdue(chart: Chart, today: date) -> list[Seat]:
    """The seats past their end date or that of a cohort holding them whose ended_at is not set yet."""
    return [seat for seat in chart.seats.values() if seat.ended_at is None and chart.ended(seat, today)]


def ended_primary(chart: Chart, user_id: int, today: date) -> Seat | None:
    """The person's primary seat when it ended, which puts them at A0; None while they hold a live one or none."""
    seat = chart.primary_seat(user_id, today)
    return seat if seat is not None and chart.ended(seat, today) else None


def out_of_office(chart: Chart, today: date) -> list[int]:
    """The people whose primary seat ended."""
    people = {seat.user_id for seat in chart.seats.values() if seat.user_id is not None}
    return sorted(user_id for user_id in people if ended_primary(chart, user_id, today) is not None)


def ended_refusal(chart: Chart, user_id: int, login: str, today: date, *, what: str) -> str | None:
    """Why ``login`` may not start ``what`` (a run they dispatch or ask of an agent): their primary seat ended, naming
    its unit and the day it ended; None while it is live, or they hold none."""
    seat = ended_primary(chart, user_id, today)
    if seat is None:
        return None
    unit = chart.units[seat.unit_id].slug
    return (
        f"the primary seat of {login} in unit {unit} ended on {end_day(chart, seat, today)}, which leaves them at "
        f"level {LOWEST}: {what} is refused"
    )


# Who answers for a person (plan autonomy-levels, criterion a12)


def placement(chart: Chart, user_id: int, today: date) -> tuple[str, str]:
    """The role and the unit slug of the person's primary seat; a person holding none is a member of the root."""
    seat = chart.primary_seat(user_id, today)
    if seat is None:
        return MEMBER, chart.root.slug
    return seat.role, chart.units[seat.unit_id].slug


def mentor(chart: Chart, user_id: int, today: date) -> int | None:
    """The person an intern reports to: who holds the live seat their primary seat's reports_to names; None for
    anyone who is not an intern, or when that seat ended."""
    seat = chart.primary_seat(user_id, today)
    if seat is None or seat.role != INTERN or seat.reports_to is None:
        return None
    target = chart.seats.get(seat.reports_to)
    if target is None or target.user_id is None or chart.ended(target, today):
        return None
    return target.user_id


def unit_leads(chart: Chart, user_id: int, today: date) -> list[int]:
    """The people who hold a live seat of role lead in the unit of the person's primary seat, the person aside, or in
    the nearest unit above it that has one (a cohort has its team's)."""
    seat = chart.primary_seat(user_id, today)
    unit_id = None if seat is None else seat.unit_id
    while unit_id is not None:
        leads = {
            other.user_id
            for other in chart.seats.values()
            if other.unit_id == unit_id and other.role == LEAD and other.user_id not in (None, user_id)
            if not chart.ended(other, today)
        }
        if leads:
            return sorted(leads)
        unit_id = chart.units[unit_id].parent_id
    return []


# Who may change what


@dataclass(frozen=True)
class Actor:
    user_id: int
    login: str
    admin: bool  # a hub admin, from EVO_HUB_ADMINS


def _led(chart: Chart, actor: Actor, today: date) -> list[Unit]:
    return [chart.units[unit_id] for unit_id in chart.live_leads(actor.user_id, today) if unit_id in chart.units]


def _lead_note(actor: Actor, what: str) -> str:
    return f"{what} needs a hub admin or the lead of a unit above it; {actor.login} is neither"


def unit_refusal(chart: Chart, actor: Actor, unit: Unit, today: date, *, what: str) -> str | None:
    """Why ``actor`` may not edit or archive ``unit`` (it must lie below a unit they lead); None when they may."""
    if actor.admin:
        return None
    if any(chart.is_below(unit.id, led.id) for led in _led(chart, actor, today)):
        return None
    if any(led.id == unit.id for led in _led(chart, actor, today)):
        return f"{what} needs a hub admin or the lead of a unit above it; {actor.login} leads {unit.slug} itself"
    return _lead_note(actor, what)


def create_refusal(chart: Chart, actor: Actor, parent: Unit, today: date) -> str | None:
    """Why ``actor`` may not create a unit below ``parent``; None when they may."""
    if actor.admin or any(chart.within(parent.id, led.id) for led in _led(chart, actor, today)):
        return None
    return f"creating a unit below {parent.slug} needs a hub admin or a lead of {parent.slug} or a unit above it"


def seat_refusal(chart: Chart, actor: Actor, unit: Unit, role: str, today: date, *, what: str) -> str | None:
    """Why ``actor`` may not add, edit or end a seat of ``role`` in ``unit``; None when they may."""
    if actor.admin:
        return None
    led = _led(chart, actor, today)
    if any(chart.is_below(unit.id, top.id) for top in led):
        return None
    if any(top.id == unit.id for top in led):
        if role in (MEMBER, INTERN):
            return None
        return (
            f"{what} of role {role} in {unit.slug} needs a hub admin or the lead of a unit above it; "
            f"a lead of {unit.slug} manages its member and intern seats"
        )
    return f"{what} in {unit.slug} needs a hub admin or a lead of {unit.slug} or a unit above it"


def ceiling_refusal(
    chart: Chart, actor: Actor, scope: str, target, level: str, today: date, overrides: dict[str, str] | None = None
) -> str | None:
    """Why ``actor`` may not set ``level``, with its class ``overrides``, as the ceiling of ``target`` (a Unit or a
    Seat); None when they may."""
    if actor.admin:
        return None
    if scope == UNIT:
        refused = unit_refusal(chart, actor, target, today, what=f"setting the ceiling of unit {target.slug}")
    elif target.user_id == actor.user_id:
        refused = f"{actor.login} may not set the ceiling of a seat of their own; a hub admin or a lead above may"
    else:
        unit = chart.units[target.unit_id]
        refused = seat_refusal(chart, actor, unit, target.role, today, what=f"setting the ceiling of seat {target.id}")
    if refused is not None:
        return refused
    return level_refusal(chart, actor, level, today) or class_refusal(chart, actor, level, overrides or {}, today)


def level_refusal(chart: Chart, actor: Actor, level: str, today: date) -> str | None:
    """Why ``actor`` may not set a ceiling of ``level`` anywhere: it lies above their own effective level."""
    if actor.admin:
        return None
    own = effective(chart, actor.user_id, today)
    if rank(level) > rank(own.level):
        return (
            f"{actor.login} may not set a ceiling above their own effective level {own.level} "
            f"(from {own.source}); {level} asked"
        )
    return None


def view_refusal(chart: Chart, actor: Actor, user_id: int, login: str, today: date) -> str | None:
    """Why ``actor`` may not see the autonomy of ``login``: they are neither that person, nor a hub admin, nor the lead
    of the unit of that person's primary seat (the root's without one) or of a unit above it; None when they may."""
    if actor.admin or actor.user_id == user_id:
        return None
    seat = chart.primary_seat(user_id, today)
    unit_id = chart.root.id if seat is None else seat.unit_id
    if any(chart.within(unit_id, led.id) for led in _led(chart, actor, today)):
        return None
    return (
        f"the autonomy of {login} is shown to them, a lead of a unit above them and a hub admin; {actor.login} is none"
    )


def stop_refusal(chart: Chart, actor: Actor, today: date, *, user_id=None, login=None, unit=None) -> str | None:
    """Why ``actor`` may not stop, or lift the stop of, autonomy S4 for the person ``user_id`` (``login``), for
    ``unit`` and every unit below it, or for the whole hub (neither): a person their own runs, a lead those of the units
    they lead and below (a person's primary seat decides, the root's without one), a hub admin anyone and the hub;
    None when they may."""
    if actor.admin or (user_id is not None and actor.user_id == user_id):
        return None
    led = _led(chart, actor, today)
    if user_id is not None:
        seat = chart.primary_seat(user_id, today)
        top = chart.root.id if seat is None else seat.unit_id
        if any(chart.within(top, held.id) for held in led):
            return None
        return f"stopping {login} needs {login}, a lead of a unit above them or a hub admin; {actor.login} is none"
    if unit is not None:
        if any(chart.within(unit.id, held.id) for held in led):
            return None
        return (
            f"stopping unit {unit.slug} needs a lead of it or of a unit above it, or a hub admin; {actor.login} is none"
        )
    return f"stopping the whole hub needs a hub admin; {actor.login} is not one"


def class_refusal(chart: Chart, actor: Actor, level: str, overrides: dict[str, str], today: date) -> str | None:
    """Why ``actor`` may not set a ceiling of ``level`` with ``overrides``: a class it allows lies above the mode the
    actor's own ceilings and the instance give them on that class (the rule without escalation, by class)."""
    if actor.admin:
        return None
    own = autonomy_levels.effective([*person_sources(chart, actor.user_id, today), autonomy_levels.instance_source()])
    found = autonomy_levels.escalation(autonomy_levels.cells(level, overrides), own)
    return None if found is None else f"{actor.login} may not set a ceiling where {found}"


# Checks of the shape of the tree


def parent_problem(chart: Chart, unit: Unit, parent: Unit) -> str | None:
    """Why ``unit`` may not move below ``parent``; None when it may."""
    if unit.parent_id is None:
        return "the root has no parent"
    if parent.archived_at is not None:
        return f"unit {parent.slug} is archived"
    if chart.within(parent.id, unit.id):
        return f"unit {parent.slug} lies within {unit.slug}: the tree would hold a cycle"
    return None


def archive_problem(chart: Chart, unit: Unit, today: date) -> str | None:
    """Why ``unit`` may not be archived; None when it may."""
    if unit.parent_id is None:
        return "the root is never archived"
    if unit.archived_at is not None:
        return f"unit {unit.slug} is archived already"
    if [child for child in chart.children(unit.id) if child.archived_at is None]:
        return f"unit {unit.slug} still has units below it that are not archived"
    if [seat for seat in chart.seats.values() if seat.unit_id == unit.id and not chart.ended(seat, today)]:
        return f"unit {unit.slug} still has live seats; end them first"
    return None


def reports_to_problem(chart: Chart, seat_user_id: int | None, target: Seat | None, today: date) -> str | None:
    """Why ``target`` may not be the seat a seat of ``seat_user_id`` reports to; None when it may."""
    if target is None:
        return None
    if target.user_id is None:
        return f"seat {target.id} is an agent's: reports_to names a seat of a person"
    if chart.ended(target, today):
        return f"seat {target.id} has ended: reports_to names a live seat"
    if seat_user_id is not None and target.user_id == seat_user_id:
        return "a seat never reports to a seat of the same person"
    return None
