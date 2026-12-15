"""loop_items.reason plan_held: a plan with steps not done and none pending waits for a person, not a worker.

Revision ID: 0311 (revises 0310)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0311"
down_revision = "0310"
branch_labels = None
depends_on = None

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
    *("acceptance_gap", "out_of_scope"),
)
PLAN_HELD = "plan_held"
REASONS = (*OLD_REASONS, PLAN_HELD)
EVENT_KINDS = (
    *("created", "ready", "admitted", "dispatched", "waiting", "failed"),
    *("triaged", "asked", "done", "cancelled", "noted"),
)
MAX_KEY_CHARS = 500
MAX_NAME_CHARS = 100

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
    _swap(ITEMS, ITEMS_CHECK, _items(REASONS))
    _swap(EVENTS, EVENTS_CHECK, _events(REASONS))


def downgrade() -> None:
    items = sa.table(ITEMS, col("id"), col("state"), col("reason"))
    events = sa.table(EVENTS, col("id"), col("state"), col("reason"))
    op.execute(items.update().where(items.c.reason == PLAN_HELD).values(state="queued", reason=None))
    op.execute(events.update().where(events.c.reason == PLAN_HELD).values(reason=None))
    _swap(ITEMS, ITEMS_CHECK, _items(OLD_REASONS))
    _swap(EVENTS, EVENTS_CHECK, _events(OLD_REASONS))
