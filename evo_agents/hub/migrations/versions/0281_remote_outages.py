"""The outages of Git remotes."""

import sqlalchemy as sa
from alembic import op

revision = "0281"
down_revision = "0280"
branch_labels = None
depends_on = None

TABLE = "remote_outages"
KINDS = (
    "tls",
    "dns",
    "route",
    "timeout",
    "refused",
    "other",
)
OPEN_KEY = f"{TABLE}_open_key"
ENDED_INDEX = f"{TABLE}_ended_at_idx"

col = sa.column


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("since", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_probe_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("probe_error", sa.Text(), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(col("kind").in_(KINDS), name=f"{TABLE}_kind_check"),
    )
    op.create_index(OPEN_KEY, TABLE, ["host"], unique=True, postgresql_where=col("ended_at").is_(None))
    op.create_index(ENDED_INDEX, TABLE, ["ended_at"])


def downgrade() -> None:
    op.drop_index(ENDED_INDEX, table_name=TABLE)
    op.drop_index(OPEN_KEY, table_name=TABLE)
    op.drop_table(TABLE)
