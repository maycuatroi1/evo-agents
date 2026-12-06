"""How a claim of a canvas is delivered: by code or by an action."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0139"
down_revision = "0138"
branch_labels = None
depends_on = None

TABLE = "canvas_claims"
COLUMN = "delivery"
CHECK = "canvas_claims_delivery_check"
DELIVERIES = ("code", "action")
ACT = "act"
ITEMS = "loop_items"
ITEMS_CHECK = "loop_items_check"
OLD_KINDS = (
    *("brainstorm", "use_case", "build", "deliver", "discover"),
    *("growth_idea", "growth_draft", "growth_publish", "growth_invite", "growth_review"),
)
OLD_BUSINESS = ("brainstorm", "use_case", "discover", *OLD_KINDS[5:])
CYCLES = ("business", "development")
STATES = ("queued", "running", "watching", "waiting_human", "done", "cancelled")
FINISHED = ("done", "cancelled")
REASONS = (
    *("breaker", "concurrency", "rate", "worker", "type_refused"),
    *("stable", "auto_tasks", "split", "merge_queue", "triage"),
    *("srs_review", "srs_finding", "srs_changes", "author_question", "run_decision", "loop_decision"),
    *("merge_blocked", "merge_manual"),
    *("claim_invalidated", "claim_retired", "goal_paused", "goal_closed", "loop_off", "task_closed"),
    *("no_frame_task", "person", "dropped", "manual", "plugin_off"),
)
MAX_KEY_CHARS = 500
MAX_NAME_CHARS = 100

col = sa.column


def _items(kinds: tuple, business: tuple) -> sa.ColumnElement:
    state = col("state")
    return sa.and_(
        col("kind").in_(kinds),
        col("cycle").in_(CYCLES),
        col("kind").in_(business) == (col("cycle") == "business"),
        sa.func.char_length(col("key")).between(1, MAX_KEY_CHARS),
        state.in_(STATES),
        col("reason").in_(REASONS),
        sa.func.jsonb_typeof(col("detail", postgresql.JSONB)) == "object",
        col("attempts") >= 0,
        col("failures") >= 0,
        sa.func.char_length(col("owner")).between(1, MAX_NAME_CHARS),
        sa.func.char_length(col("engine")).between(1, MAX_NAME_CHARS),
        state.in_(FINISHED) == col("finished_at").is_not(None),
    )


def _kinds(kinds: tuple, business: tuple) -> None:
    op.drop_constraint(ITEMS_CHECK, ITEMS, type_="check")
    op.create_check_constraint(ITEMS_CHECK, ITEMS, _items(kinds, business))


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), server_default="code", nullable=False))
    op.create_check_constraint(CHECK, TABLE, col(COLUMN).in_(DELIVERIES))
    _kinds((*OLD_KINDS, ACT), (*OLD_BUSINESS, ACT))


def downgrade() -> None:
    items = sa.table(ITEMS, col("id"), col("kind"))
    op.execute(items.delete().where(items.c.kind == ACT))
    _kinds(OLD_KINDS, OLD_BUSINESS)
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
