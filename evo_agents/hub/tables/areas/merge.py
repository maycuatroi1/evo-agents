"""Tables of the hub's merge queue, its events, audit samples, breakers and merge checks."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    column,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import id_column, stamp, when


def _queue(metadata: MetaData) -> Table:
    table = Table(
        "merge_queue",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("iid", Integer),
        Column("source", Text, nullable=False),
        Column("target_branch", Text, nullable=False),
        Column("source_branch", Text, nullable=False),
        Column("run_id", BigInteger),
        Column("plan_id", Text),
        Column("steps", JSONB, nullable=False, server_default="[]"),
        Column("change_id", BigInteger),
        Column("profile", Text),
        Column("model", Text),
        Column("title", Text),
        Column("description", Text),
        Column("web_url", Text),
        Column("state", Text, nullable=False, server_default="gating"),
        Column("reason", Text),
        Column("head_sha", Text),
        when("head_at"),
        Column("fingerprint", Text),
        Column("verdict", JSONB),
        Column("risk", JSONB),
        Column("judge_run_id", BigInteger),
        Column("judge_key", Text),
        Column("judge_attempts", SmallInteger, nullable=False, server_default="0"),
        Column("commented", Text),
        when("queued_at"),
        when("merged_at"),
        Column("before_sha", Text),
        Column("after_sha", Text),
        stamp("created_at"),
        stamp("updated_at"),
        Column("rebases", SmallInteger, nullable=False, server_default="0"),
        Column("reverts_id", BigInteger),
        Column("uat_result", Text),
        when("uat_at"),
        Column("prod_result", Text),
        when("prod_at"),
        when("waits_since"),
        Column("follow", JSONB, nullable=False, server_default="{}"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="merge_queue_project_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="merge_queue_run_id_fkey"),
        ForeignKeyConstraint(
            ["change_id"], ["curator_changes.id"], ondelete="SET NULL", name="merge_queue_change_id_fkey"
        ),
        ForeignKeyConstraint(["judge_run_id"], ["runs.id"], ondelete="SET NULL", name="merge_queue_judge_run_id_fkey"),
        ForeignKeyConstraint(
            ["reverts_id"], ["merge_queue.id"], ondelete="CASCADE", name="merge_queue_reverts_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="merge_queue_pkey"),
        UniqueConstraint("project_id", "repo", "iid", name="merge_queue_project_id_repo_iid_key"),
        Index("merge_queue_state_idx", "project_id", "state", "id"),
        Index("merge_queue_judge_run_idx", "judge_run_id"),
        Index("merge_queue_run_idx", "run_id"),
        Index("merge_queue_reverts_idx", "reverts_id"),
    )
    Index(
        "merge_queue_plan_key",
        table.c.project_id,
        table.c.repo,
        table.c.plan_id,
        unique=True,
        postgresql_where=table.c.source == "plan",
    )
    Index(
        "merge_queue_turn_key",
        table.c.project_id,
        table.c.repo,
        table.c.target_branch,
        unique=True,
        postgresql_where=table.c.state.in_(("rebasing", "testing", "merging")),
    )
    return table


def _events(metadata: MetaData) -> Table:
    return Table(
        "merge_events",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("queue_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("gate", SmallInteger),
        Column("passed", Boolean),
        Column("reason", Text),
        Column("sha", Text),
        Column("run_id", BigInteger),
        Column("detail", JSONB, nullable=False, server_default="{}"),
        stamp("created_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="merge_events_project_id_fkey"),
        ForeignKeyConstraint(["queue_id"], ["merge_queue.id"], ondelete="CASCADE", name="merge_events_queue_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="merge_events_run_id_fkey"),
        PrimaryKeyConstraint("id", name="merge_events_pkey"),
        Index("merge_events_queue_idx", "queue_id", "id"),
        Index("merge_events_project_idx", "project_id", "id"),
    )


def _samples(metadata: MetaData) -> Table:
    return Table(
        "merge_samples",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("queue_id", BigInteger, nullable=False),
        Column("result", Text),
        Column("note", Text),
        Column("answered_by", BigInteger),
        when("answered_at"),
        stamp("created_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="merge_samples_project_id_fkey"),
        ForeignKeyConstraint(["queue_id"], ["merge_queue.id"], ondelete="CASCADE", name="merge_samples_queue_id_fkey"),
        ForeignKeyConstraint(["answered_by"], ["users.id"], ondelete="SET NULL", name="merge_samples_answered_by_fkey"),
        PrimaryKeyConstraint("id", name="merge_samples_pkey"),
        UniqueConstraint("queue_id", name="merge_samples_queue_id_key"),
        Index("merge_samples_project_idx", "project_id", "id"),
    )


def _breakers(metadata: MetaData) -> Table:
    return Table(
        "merge_breakers",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("state", Text, nullable=False, server_default="armed"),
        Column("cause", Text),
        Column("reason", Text),
        when("tripped_at"),
        Column("trips", Integer, nullable=False, server_default="0"),
        Column("resumed_by", BigInteger),
        when("resumed_at"),
        when("red_since"),
        stamp("created_at"),
        stamp("updated_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="merge_breakers_project_id_fkey"
        ),
        ForeignKeyConstraint(["resumed_by"], ["users.id"], ondelete="SET NULL", name="merge_breakers_resumed_by_fkey"),
        PrimaryKeyConstraint("id", name="merge_breakers_pkey"),
        UniqueConstraint("project_id", "repo", name="merge_breakers_project_id_repo_key"),
    )


def check_table(metadata: MetaData) -> Table:
    return Table(
        "merge_checks",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("number", Integer, nullable=False),
        Column("run_id", BigInteger),
        Column("plan_id", Text),
        Column("model", Text),
        Column("title", Text),
        Column("description", Text),
        Column("web_url", Text),
        Column("source_branch", Text, nullable=False),
        Column("base_branch", Text, nullable=False),
        Column("head_sha", Text, nullable=False),
        Column("base_sha", Text),
        Column("state", Text, nullable=False, server_default="judging"),
        Column("reason", Text),
        Column("verdict", JSONB),
        Column("risk", JSONB),
        Column("judge_run_id", BigInteger),
        Column("judge_key", Text),
        Column("judge_attempts", SmallInteger, nullable=False, server_default="0"),
        Column("decision_id", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="merge_checks_project_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="merge_checks_run_id_fkey"),
        ForeignKeyConstraint(["judge_run_id"], ["runs.id"], ondelete="SET NULL", name="merge_checks_judge_run_id_fkey"),
        ForeignKeyConstraint(
            ["decision_id"], ["decisions.id"], ondelete="SET NULL", name="merge_checks_decision_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="merge_checks_pkey"),
        CheckConstraint(column("state").in_(("judging", "passed", "failed")), name="merge_checks_state_check"),
        CheckConstraint(column("judge_attempts") >= 0, name="merge_checks_judge_attempts_check"),
        UniqueConstraint("project_id", "repo", "number", name="merge_checks_project_id_repo_number_key"),
        Index("merge_checks_state_idx", "state", "id"),
        Index("merge_checks_judge_run_idx", "judge_run_id"),
    )


def merge_tables(metadata: MetaData) -> tuple[Table, Table, Table, Table]:
    return _queue(metadata), _events(metadata), _samples(metadata), _breakers(metadata)
