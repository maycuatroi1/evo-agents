"""The networks of a project, and what a worker's daemon last found of them."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0290"
down_revision = "0289"
branch_labels = None
depends_on = None

TABLE = "project_networks"
NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,39}$"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("targets", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("unreached_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{TABLE}_updated_by_fkey"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("project_id", "name", name=f"{TABLE}_project_id_name_key"),
        sa.CheckConstraint(sa.column("name").regexp_match(NAME_PATTERN), name=f"{TABLE}_name_check"),
        sa.CheckConstraint("jsonb_typeof(targets) = 'array'", name=f"{TABLE}_targets_check"),
    )
    op.add_column(
        "workers",
        sa.Column("networks", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("workers", "networks")
    op.drop_table(TABLE)
