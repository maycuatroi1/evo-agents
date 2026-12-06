"""The rules each run loaded into its prompt, and those its budget cut."""

import sqlalchemy as sa
from alembic import op

revision = "0296"
down_revision = "0295"
branch_labels = None
depends_on = None

NAME = "rule_loads"
OUTCOMES = ("loaded", "cut")


def upgrade() -> None:
    op.create_table(
        NAME,
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("rule_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name=f"{NAME}_run_id_fkey"),
        sa.ForeignKeyConstraint(["rule_id"], ["rules.id"], ondelete="CASCADE", name=f"{NAME}_rule_id_fkey"),
        sa.PrimaryKeyConstraint("run_id", "rule_id", name=f"{NAME}_pkey"),
        sa.CheckConstraint(sa.column("outcome").in_(OUTCOMES), name=f"{NAME}_outcome_check"),
    )
    op.create_index(f"{NAME}_rule_idx", NAME, ["rule_id", "loaded_at"])


def downgrade() -> None:
    op.drop_index(f"{NAME}_rule_idx", table_name=NAME)
    op.drop_table(NAME)
