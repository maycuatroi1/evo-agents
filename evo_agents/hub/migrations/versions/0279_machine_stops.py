"""The stops of machines, and the notice machine_stopped a member may turn off."""

import sqlalchemy as sa
from alembic import op

revision = "0279"
down_revision = "0278"
branch_labels = None
depends_on = None

TABLE = "machine_stops"
NOTICE = "machine_stopped"
MUTABLE_0090 = ("run_outputs",)
CHECK = "notification_mutes_check"

col = sa.column


def _check(kinds) -> None:
    op.drop_constraint(CHECK, "notification_mutes", type_="check")
    op.create_check_constraint(CHECK, "notification_mutes", col("notice_kind").in_(kinds))


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("machine", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name=f"{TABLE}_owner_id_fkey"),
        sa.PrimaryKeyConstraint("machine", "owner_id", name=f"{TABLE}_pkey"),
    )
    _check((*MUTABLE_0090, NOTICE))


def downgrade() -> None:
    mutes = sa.table("notification_mutes", col("notice_kind"))
    op.execute(mutes.delete().where(mutes.c.notice_kind == NOTICE))
    _check(MUTABLE_0090)
    op.drop_table(TABLE)
