"""Autonomy levels: the class overrides, environments and workers of a ceiling, and autonomy_prefs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0112"
down_revision = "0111"
branch_labels = None
depends_on = None

LEVELS = ("A0", "A1", "A2", "A3", "A4", "A5")
MAX_PLACES = 100

col = sa.column


def _ceilings() -> None:
    op.add_column(
        "autonomy_ceilings",
        sa.Column("overrides", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column(
        "autonomy_ceilings", sa.Column("environments", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False)
    )
    op.add_column(
        "autonomy_ceilings", sa.Column("workers", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False)
    )
    op.create_check_constraint(
        "autonomy_ceilings_classes_check",
        "autonomy_ceilings",
        sa.and_(
            sa.func.jsonb_typeof(col("overrides")) == "object",
            sa.func.cardinality(col("environments")) <= MAX_PLACES,
            sa.func.cardinality(col("workers")) <= MAX_PLACES,
        ),
    )


def _prefs() -> None:
    op.create_table(
        "autonomy_prefs",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("overrides", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="autonomy_prefs_user_id_fkey"),
        sa.PrimaryKeyConstraint("user_id", "revision", name="autonomy_prefs_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("level").in_(LEVELS),
                col("revision") >= 1,
                sa.func.jsonb_typeof(col("overrides")) == "object",
            ),
            name="autonomy_prefs_check",
        ),
    )


def upgrade() -> None:
    _ceilings()
    _prefs()


def downgrade() -> None:
    op.drop_table("autonomy_prefs")
    op.drop_constraint("autonomy_ceilings_classes_check", "autonomy_ceilings", type_="check")
    op.drop_column("autonomy_ceilings", "workers")
    op.drop_column("autonomy_ceilings", "environments")
    op.drop_column("autonomy_ceilings", "overrides")
