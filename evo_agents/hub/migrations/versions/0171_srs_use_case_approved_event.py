"""An event plugins may take: one use case of a version in review, approved."""

import sqlalchemy as sa
from alembic import op

revision = "0171"
down_revision = "0170"
branch_labels = None
depends_on = None

DELIVERY_KINDS_0165 = (
    "run.state",
    "chat.message",
    "plan.step",
    "notification",
    "task.result",
    "canvas.claim",
    "canvas.baseline",
    "signal.posted",
    "srs.version.approved",
    "tasks.status",
    "agent.answer",
    "chat.bridge",
)
NEW_EVENT = "srs.use_case.approved"
DELIVERY_KINDS = (*DELIVERY_KINDS_0165, NEW_EVENT)
DELIVERY_STATES = ("pending", "delivered", "failed")
NAME_PATTERN = "^[a-z][a-z0-9_-]{0,62}$"
MAX_ERROR_CHARS = 2000

col = sa.column


def _deliveries(kinds) -> None:
    op.drop_constraint("plugin_deliveries_check", "plugin_deliveries", type_="check")
    op.create_check_constraint(
        "plugin_deliveries_check",
        "plugin_deliveries",
        sa.and_(
            col("kind").in_(kinds),
            col("contribution").regexp_match(NAME_PATTERN),
            col("state").in_(DELIVERY_STATES),
            col("attempts") >= 0,
            sa.func.char_length(col("last_error")) <= MAX_ERROR_CHARS,
            (col("state") == "delivered") == col("delivered_at").is_not(None),
        ),
    )


def upgrade() -> None:
    _deliveries(DELIVERY_KINDS)


def downgrade() -> None:
    for name in ("plugin_deliveries", "hub_events"):
        rows = sa.table(name, col("kind"))
        op.execute(rows.delete().where(rows.c.kind == NEW_EVENT))
    _deliveries(DELIVERY_KINDS_0165)
