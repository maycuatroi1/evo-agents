"""The results of the acceptance criteria of use cases: srs_acceptance_results.

Revision ID: 0291
Revises: 0290
Create Date: 2026-12-04

Plan delivered-means-verified, step 1. Each row is one result of a criterion (ac1 and up, read from a use case's
expectation as one version has it): the version and the criterion's id it was recorded on, the digest and the words of
the criterion then, the outcome (passed or failed, which carry at least one piece of evidence; waived, which carries a
reason as its note; or cleared), the evidence as a JSON array (a URL, a file of the hub's blob store or an output of a
run), the environment, a note, the member who recorded it and the run whose agent did. No row exists before this
revision, so nothing is filled.

Step 3 of the plan: loop_items.reason and loop_item_events.reason take ``acceptance_gap``, the reason of a build of the
Loop whose plan leaves out an acceptance criterion of its use cases, or asks a blocking question, and that waits for
the owner of the use case. The names below are copies of ``evo_agents.hub.server.loop.model`` as of this revision, never
imports; the kinds, cycles, states and reasons of 0269 stand, so every row before still satisfies the new checks.

Going back drops the table, with every result and its evidence; the files the evidence names stay in the blob store.
The work items and ledger rows of reason acceptance_gap take author_question, which 0269 has, and the checks of 0269
come back.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0291"
down_revision = "0290"
branch_labels = None
depends_on = None

RESULTS = "srs_acceptance_results"
OUTCOMES = ("passed", "failed", "waived", "cleared")

col = sa.column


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
)
GAP = "acceptance_gap"
REASONS = (*OLD_REASONS, GAP)
EVENT_KINDS = (
    *("created", "ready", "admitted", "dispatched", "waiting", "failed"),
    *("triaged", "asked", "done", "cancelled", "noted"),
)
MAX_KEY_CHARS = 500
MAX_NAME_CHARS = 100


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


def _key(column: str, target: str, *, ondelete: str):
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{RESULTS}_{column}_fkey")


def upgrade() -> None:
    evidence = col("evidence")
    op.create_table(
        RESULTS,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("words", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("environment", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("recorded_by", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("document_id", "srs_documents", ondelete="CASCADE"),
        _key("item_id", "srs_items", ondelete="CASCADE"),
        _key("version_id", "srs_versions", ondelete="CASCADE"),
        _key("recorded_by", "users", ondelete="RESTRICT"),
        _key("run_id", "runs", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"{RESULTS}_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("outcome").in_(OUTCOMES),
                col("criterion").op("~")("^ac[1-9][0-9]{0,3}$"),
                sa.func.jsonb_typeof(evidence) == "array",
                sa.or_(col("outcome").notin_(("passed", "failed")), sa.func.jsonb_array_length(evidence) >= 1),
                sa.or_(col("outcome") != "waived", col("note") != ""),
            ),
            name=f"{RESULTS}_check",
        ),
    )
    op.create_index(f"{RESULTS}_item_idx", RESULTS, ["item_id", "digest", "id"])
    op.create_index(f"{RESULTS}_document_idx", RESULTS, ["document_id", "id"])
    op.create_index(f"{RESULTS}_run_idx", RESULTS, ["run_id"])
    _swap(ITEMS, ITEMS_CHECK, _items(REASONS))
    _swap(EVENTS, EVENTS_CHECK, _events(REASONS))


def downgrade() -> None:
    items = sa.table(ITEMS, col("id"), col("reason"))
    events = sa.table(EVENTS, col("id"), col("reason"))
    op.execute(items.update().where(items.c.reason == GAP).values(reason="author_question"))
    op.execute(events.update().where(events.c.reason == GAP).values(reason="author_question"))
    _swap(ITEMS, ITEMS_CHECK, _items(OLD_REASONS))
    _swap(EVENTS, EVENTS_CHECK, _events(OLD_REASONS))
    op.drop_table(RESULTS)
