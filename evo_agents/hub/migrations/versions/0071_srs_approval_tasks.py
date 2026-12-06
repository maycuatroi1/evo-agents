"""The tasks of an approved SRS version: what the hub did to a project's tasks when a version of a BA document was
approved while the project enabled the plugin tasks."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None

TABLE = "srs_approval_tasks"


def _key(column: str, target: str, *, ondelete: str):
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{TABLE}_{column}_fkey")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("previous_version", sa.Integer(), nullable=True),
        sa.Column("approved_by", sa.BigInteger(), nullable=False),
        sa.Column("split_run_id", sa.BigInteger(), nullable=True),
        sa.Column("outcome", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("version_id", "srs_versions", ondelete="CASCADE"),
        _key("approved_by", "users", ondelete="RESTRICT"),
        _key("split_run_id", "runs", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("version_id", name=f"{TABLE}_version_id_key"),
        sa.UniqueConstraint("split_run_id", name=f"{TABLE}_split_run_id_key"),
    )
    outcome = sa.column("outcome")
    op.create_check_constraint(f"{TABLE}_outcome_check", TABLE, sa.func.jsonb_typeof(outcome) == "object")


def downgrade() -> None:
    op.drop_table(TABLE)
