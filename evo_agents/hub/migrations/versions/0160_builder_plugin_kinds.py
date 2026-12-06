"""@builder's proposals of a new plugin, of installing it on the hub, and of listing it on a market."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0160"
down_revision = "0159"
branch_labels = None
depends_on = None

KINDS_0143 = ("branding", "features", "plugin_config", "agent", "policy", "problem", "goal", "opportunity")
ACTIONS = ("plugin", "plugin_install", "plugin_listing")
KINDS = (*KINDS_0143, *ACTIONS)
STATES = ("pending", "applied", "rejected", "failed", "rolled_back")
MAX_SUMMARY_CHARS = 500
MAX_ERROR_CHARS = 2000
MAX_OUTCOME_CHARS = 2000
PROPOSAL_CHECK = "builder_proposals_check"
NOTICE = "builder_proposal"

col = sa.column


def _proposal_check(kinds, *outcome) -> None:
    state = col("state")
    op.drop_constraint(PROPOSAL_CHECK, "builder_proposals", type_="check")
    op.create_check_constraint(
        PROPOSAL_CHECK,
        "builder_proposals",
        sa.and_(
            col("kind").in_(kinds),
            state.in_(STATES),
            sa.func.char_length(col("summary")).between(1, MAX_SUMMARY_CHARS),
            sa.func.char_length(col("error")) <= MAX_ERROR_CHARS,
            col("base_version") >= 0,
            (state == "pending") == col("decided_at").is_(None),
            (state == "pending") == col("decided_by").is_(None),
            state.in_(("applied", "rolled_back")) == col("applied_version").is_not(None),
            (state == "rolled_back") == col("rollback_version").is_not(None),
            *outcome,
        ),
    )


def upgrade() -> None:
    op.add_column("builder_proposals", sa.Column("opened_run_id", sa.BigInteger()))
    op.add_column("builder_proposals", sa.Column("outcome", sa.Text()))
    op.create_foreign_key(
        "builder_proposals_opened_run_id_fkey",
        "builder_proposals",
        "runs",
        ["opened_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    _proposal_check(KINDS, sa.func.char_length(col("outcome")).between(1, MAX_OUTCOME_CHARS))


def downgrade() -> None:
    proposals = sa.table("builder_proposals", col("kind"))
    notifications = sa.table("notifications", col("notice_kind"), col("details", postgresql.JSONB))
    op.execute(
        notifications.delete().where(
            notifications.c.notice_kind == NOTICE, notifications.c.details["kind"].astext.in_(ACTIONS)
        )
    )
    op.execute(proposals.delete().where(proposals.c.kind.in_(ACTIONS)))
    _proposal_check(KINDS_0143)
    op.drop_constraint("builder_proposals_opened_run_id_fkey", "builder_proposals", type_="foreignkey")
    op.drop_column("builder_proposals", "outcome")
    op.drop_column("builder_proposals", "opened_run_id")
