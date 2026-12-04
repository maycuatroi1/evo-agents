"""Decisions that ask what an open one asks already, the answer rules of a project, and the work item of the Loop
that waits because its use cases are out of the project's scope.

Revision ID: 0293
Revises: 0292
Create Date: 2026-12-04

Plan decisions-without-owner-waits, step 2. decisions gains merged_into, the open decision of the same project that
asks the same thing, whose answer this one takes (NULL: it asks its person itself), and rule_id, the answer rule that
answered it or that its answer set. decision_rules holds each rule a person set while answering: the project, the category, the question it
was set on, the option chosen (its key and label) and the words given, the decision it was set on, who set it and when,
and who dropped it and when. Every row this revision finds keeps NULL in both new columns: no decision was merged into
another or answered by a rule before it.

loop_items.reason and loop_item_events.reason take ``out_of_scope``: a build of the Loop that waits because the repo of
its use cases is no repo of the project, or an answer rule closed it. The kinds, states and other reasons of 0291
stand, so every row of the older revision still satisfies the new checks. The names below are copies of 0291's, never
imports.

Going back gives the work items and ledger rows of reason out_of_scope the reason manual, puts 0291's checks back,
drops both columns and the table.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0293"
down_revision = "0292"
branch_labels = None
depends_on = None

DECISIONS = "decisions"
RULES = "decision_rules"
ITEMS, ITEMS_CHECK = "loop_items", "loop_items_check"
EVENTS, EVENTS_CHECK = "loop_item_events", "loop_item_events_check"
KINDS = (
    *("brainstorm", "use_case", "build", "deliver", "discover"),
    *("growth_idea", "growth_draft", "growth_publish", "growth_invite", "growth_review"),
    "act",
)
BUSINESS = ("brainstorm", "use_case", "discover", *KINDS[5:])
CYCLES = ("business", "development")
STATES = ("queued", "running", "watching", "waiting_human", "done", "cancelled")
FINISHED = ("done", "cancelled")
OLD_REASONS = (
    *("breaker", "concurrency", "rate", "worker", "type_refused"),
    *("stable", "auto_tasks", "split", "merge_queue", "triage"),
    *("srs_review", "srs_finding", "srs_changes", "author_question", "run_decision", "loop_decision"),
    *("merge_blocked", "merge_manual"),
    *("claim_invalidated", "claim_retired", "goal_paused", "goal_closed", "loop_off", "task_closed"),
    *("no_frame_task", "person", "dropped", "manual", "plugin_off", "baseline"),
    "acceptance_gap",
)
OUT_OF_SCOPE = "out_of_scope"
REASONS = (*OLD_REASONS, OUT_OF_SCOPE)
EVENT_KINDS = (
    *("created", "ready", "admitted", "dispatched", "waiting", "failed"),
    *("triaged", "asked", "done", "cancelled", "noted"),
)
MAX_KEY_CHARS = 500
MAX_NAME_CHARS = 100
MAX_CATEGORY_CHARS = 64

col = sa.column


def _object(name: str):
    return sa.func.jsonb_typeof(col(name, postgresql.JSONB)) == "object"


def _items(reasons: tuple) -> sa.ColumnElement:
    state = col("state")
    return sa.and_(
        col("kind").in_(KINDS),
        col("cycle").in_(CYCLES),
        col("kind").in_(BUSINESS) == (col("cycle") == "business"),
        sa.func.char_length(col("key")).between(1, MAX_KEY_CHARS),
        state.in_(STATES),
        col("reason").in_(reasons),
        _object("detail"),
        col("attempts") >= 0,
        col("failures") >= 0,
        sa.func.char_length(col("owner")).between(1, MAX_NAME_CHARS),
        sa.func.char_length(col("engine")).between(1, MAX_NAME_CHARS),
        state.in_(FINISHED) == col("finished_at").is_not(None),
    )


def _events(reasons: tuple) -> sa.ColumnElement:
    return sa.and_(
        col("kind").in_(EVENT_KINDS), col("state").in_(STATES), col("reason").in_(reasons), _object("detail")
    )


def _swap(table: str, name: str, check: sa.ColumnElement) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, check)


def upgrade() -> None:
    op.create_table(
        RULES,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("option_key", sa.Text(), nullable=True),
        sa.Column("option_label", sa.Text(), nullable=True),
        sa.Column("answer_text", sa.Text(), nullable=True),
        sa.Column("decision_id", sa.BigInteger(), nullable=True),
        sa.Column("item_key", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("dropped_by", sa.BigInteger(), nullable=True),
        sa.Column("dropped_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="decision_rules_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["decisions.id"], ondelete="SET NULL", name="decision_rules_decision_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="RESTRICT", name="decision_rules_created_by_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["dropped_by"], ["users.id"], ondelete="RESTRICT", name="decision_rules_dropped_by_fkey"
        ),
        sa.CheckConstraint(
            sa.and_(
                sa.func.char_length(col("category")).between(1, MAX_CATEGORY_CHARS),
                sa.func.char_length(col("question")) >= 1,
                sa.or_(col("option_key").is_not(None), col("answer_text").is_not(None)),
                col("dropped_at").is_(None) == col("dropped_by").is_(None),
            ),
            name="decision_rules_check",
        ),
        sa.PrimaryKeyConstraint("id", name="decision_rules_pkey"),
    )
    op.create_index(
        "decision_rules_live_idx",
        RULES,
        ["project_id", "category"],
        postgresql_where=col("dropped_at").is_(None),
    )
    op.add_column(DECISIONS, sa.Column("merged_into", sa.BigInteger(), nullable=True))
    op.add_column(DECISIONS, sa.Column("rule_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "decisions_merged_into_fkey", DECISIONS, DECISIONS, ["merged_into"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key("decisions_rule_id_fkey", DECISIONS, RULES, ["rule_id"], ["id"], ondelete="SET NULL")
    op.create_index("decisions_twins_idx", DECISIONS, ["merged_into"], postgresql_where=col("merged_into").is_not(None))
    _swap(ITEMS, ITEMS_CHECK, _items(REASONS))
    _swap(EVENTS, EVENTS_CHECK, _events(REASONS))


def downgrade() -> None:
    items = sa.table(ITEMS, col("id"), col("reason"))
    events = sa.table(EVENTS, col("id"), col("reason"))
    op.execute(items.update().where(items.c.reason == OUT_OF_SCOPE).values(reason="manual"))
    op.execute(events.update().where(events.c.reason == OUT_OF_SCOPE).values(reason="manual"))
    _swap(ITEMS, ITEMS_CHECK, _items(OLD_REASONS))
    _swap(EVENTS, EVENTS_CHECK, _events(OLD_REASONS))
    op.drop_index("decisions_twins_idx", table_name=DECISIONS)
    op.drop_constraint("decisions_rule_id_fkey", DECISIONS, type_="foreignkey")
    op.drop_constraint("decisions_merged_into_fkey", DECISIONS, type_="foreignkey")
    op.drop_column(DECISIONS, "rule_id")
    op.drop_column(DECISIONS, "merged_into")
    op.drop_index("decision_rules_live_idx", table_name=RULES)
    op.drop_table(RULES)
