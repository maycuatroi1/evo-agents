"""Tables of the daily release: schedules, cycles, runs, tags and checks."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.releases.core import UNFINISHED
from evo_agents.hub.tables.columns import id_column, stamp, when


def _schedules(metadata: MetaData) -> Table:
    return Table(
        "release_schedules",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("check_at", Text, nullable=False),
        Column("timezone", Text, nullable=False),
        Column("target_ref", Text, nullable=False),
        Column("tag_pattern", Text, nullable=False),
        Column("workflow", Text, nullable=False),
        Column("paths", JSONB, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("updated_by", BigInteger, nullable=False),
        stamp("created_at"),
        stamp("updated_at"),
        when("paused_at"),
        Column("paused_by", BigInteger),
        Column("check_command", Text),
        Column("pretag_workflow", Text),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="release_schedules_owner_id_fkey"),
        ForeignKeyConstraint(["paused_by"], ["users.id"], ondelete="RESTRICT", name="release_schedules_paused_by_fkey"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="release_schedules_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["updated_by"], ["users.id"], ondelete="RESTRICT", name="release_schedules_updated_by_fkey"
        ),
        PrimaryKeyConstraint("id", name="release_schedules_pkey"),
        UniqueConstraint("project_id", name="release_schedules_project_id_key"),
    )


def _cycles(metadata: MetaData) -> Table:
    cycles = Table(
        "release_cycles",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("schedule_id", BigInteger, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        Column("start", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("local_day", Date, nullable=False),
        Column("base_tag", Text),
        Column("base_commit", Text),
        Column("target_ref", Text, nullable=False),
        Column("target_commit", Text),
        Column("changed_paths", JSONB, nullable=False, server_default="[]"),
        Column("stop_reason", Text),
        Column("span", JSONB),
        stamp("opened_at"),
        stamp("updated_at"),
        when("ended_at"),
        Column("stop_cause", Text),
        Column("decision_id", BigInteger),
        Column("triage_chat_id", BigInteger),
        Column("triage_root_id", BigInteger),
        Column("retries", JSONB, nullable=False, server_default="{}"),
        ForeignKeyConstraint(
            ["decision_id"], ["decisions.id"], ondelete="SET NULL", name="release_cycles_decision_id_fkey"
        ),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="release_cycles_owner_id_fkey"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="release_cycles_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["schedule_id"], ["release_schedules.id"], ondelete="CASCADE", name="release_cycles_schedule_id_fkey"
        ),
        ForeignKeyConstraint(
            ["triage_chat_id"], ["chats.id"], ondelete="SET NULL", name="release_cycles_triage_chat_id_fkey"
        ),
        ForeignKeyConstraint(
            ["triage_root_id"], ["chat_messages.id"], ondelete="SET NULL", name="release_cycles_triage_root_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="release_cycles_pkey"),
    )
    Index(
        "release_cycles_unfinished_key",
        cycles.c.schedule_id,
        unique=True,
        postgresql_where=cycles.c.state.in_(UNFINISHED),
    )
    Index("release_cycles_schedule_idx", cycles.c.schedule_id, cycles.c.id)
    return cycles


def _runs(metadata: MetaData) -> Table:
    return Table(
        "release_runs",
        metadata,
        Column("run_id", BigInteger, nullable=False),
        Column("cycle_id", BigInteger, nullable=False),
        Column("mode", Text, nullable=False),
        Column("tag", Text),
        stamp("created_at"),
        Column("version", Text),
        Column("branch", Text),
        Column("head_commit", Text),
        Column("decision", Text),
        Column("pull_number", BigInteger),
        Column("pull_url", Text),
        Column("merge_commit", Text),
        Column("tagged", Text),
        when("tagged_at"),
        Column("land_state", Text),
        Column("land_reason", Text),
        Column("land_tries", Integer, nullable=False, server_default="0"),
        Column("fixes_run", BigInteger),
        Column("ci_state", Text),
        when("ci_since"),
        Column("ci_run_id", BigInteger),
        Column("ci_url", Text),
        Column("ci_attempt", Integer),
        Column("ci_reruns", Integer, nullable=False, server_default="0"),
        Column("ci_rerun_of_attempt", Integer),
        when("ci_started_at"),
        Column("ci_failures", JSONB),
        Column("ci_problem", Text),
        ForeignKeyConstraint(
            ["cycle_id"], ["release_cycles.id"], ondelete="CASCADE", name="release_runs_cycle_id_fkey"
        ),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="release_runs_run_id_fkey"),
        ForeignKeyConstraint(["fixes_run"], ["runs.id"], ondelete="SET NULL", name="release_runs_fixes_run_fkey"),
        PrimaryKeyConstraint("run_id", name="release_runs_pkey"),
        Index("release_runs_cycle_idx", "cycle_id", "run_id"),
    )


def _tags(metadata: MetaData) -> Table:
    return Table(
        "release_tags",
        metadata,
        id_column(),
        Column("cycle_id", BigInteger, nullable=False),
        Column("tag", Text, nullable=False),
        Column("commit", Text, nullable=False),
        Column("run_id", BigInteger),
        stamp("created_at"),
        stamp("watched_since"),
        Column("ci_state", Text, nullable=False, server_default="pending"),
        Column("workflow_run_id", BigInteger),
        Column("workflow_url", Text),
        Column("run_attempt", Integer),
        Column("reruns", Integer, nullable=False, server_default="0"),
        Column("rerun_of_attempt", Integer),
        when("started_at"),
        when("checked_at"),
        Column("failures", JSONB),
        Column("problem", Text),
        ForeignKeyConstraint(
            ["cycle_id"], ["release_cycles.id"], ondelete="CASCADE", name="release_tags_cycle_id_fkey"
        ),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="release_tags_run_id_fkey"),
        PrimaryKeyConstraint("id", name="release_tags_pkey"),
        UniqueConstraint("cycle_id", "tag", name="release_tags_cycle_id_tag_key"),
    )


def _checks(metadata: MetaData) -> Table:
    checks = Table(
        "release_checks",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("schedule_id", BigInteger, nullable=False),
        Column("trigger", Text, nullable=False),
        Column("local_day", Date, nullable=False),
        Column("requested_by", BigInteger),
        Column("outcome", Text, nullable=False),
        Column("reason", Text),
        Column("base_tag", Text),
        Column("base_commit", Text),
        Column("target_commit", Text),
        Column("changed_paths", JSONB),
        Column("cycle_id", BigInteger),
        Column("run_id", BigInteger),
        stamp("checked_at"),
        ForeignKeyConstraint(
            ["cycle_id"], ["release_cycles.id"], ondelete="SET NULL", name="release_checks_cycle_id_fkey"
        ),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="release_checks_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["requested_by"], ["users.id"], ondelete="RESTRICT", name="release_checks_requested_by_fkey"
        ),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="release_checks_run_id_fkey"),
        ForeignKeyConstraint(
            ["schedule_id"], ["release_schedules.id"], ondelete="CASCADE", name="release_checks_schedule_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="release_checks_pkey"),
    )
    Index(
        "release_checks_day_key",
        checks.c.schedule_id,
        checks.c.local_day,
        unique=True,
        postgresql_where=(checks.c.trigger == "schedule") & (checks.c.outcome != "error"),
    )
    Index("release_checks_schedule_idx", checks.c.schedule_id, checks.c.id)
    return checks


def release_tables(
    metadata: MetaData, runs: Table, active: tuple[str, ...]
) -> tuple[Table, Table, Table, Table, Table]:
    Index(
        "runs_active_release_key",
        runs.c.project_id,
        unique=True,
        postgresql_where=(runs.c.kind == "release") & runs.c.state.in_(active),
    )
    return _schedules(metadata), _cycles(metadata), _runs(metadata), _tags(metadata), _checks(metadata)
