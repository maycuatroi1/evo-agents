"""Hub settings: the versions of the branding of the hub and of which features are on, for the hub and for a project."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

KINDS = ("branding", "features")
GLOBAL_KINDS_0036 = ("skill-bundle", "plugin-bundle")
GLOBAL_KINDS = (*GLOBAL_KINDS_0036, "branding-image")

col = sa.column


def _hub_kinds(kinds) -> None:
    op.drop_constraint("blobs_hub_kind", "blobs", type_="check")
    op.create_check_constraint(
        "blobs_hub_kind", "blobs", sa.or_(col("project_id").is_not(None), col("kind").in_(kinds))
    )


def upgrade() -> None:
    op.create_table(
        "hub_settings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("values", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("rolled_back_to", sa.Integer(), nullable=True),
        sa.Column("changed_by", sa.BigInteger(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="RESTRICT", name="hub_settings_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"], ondelete="RESTRICT", name="hub_settings_changed_by_fkey"),
        sa.PrimaryKeyConstraint("id", name="hub_settings_pkey"),
        sa.UniqueConstraint(
            "kind", "project_id", "version", name="hub_settings_version_key", postgresql_nulls_not_distinct=True
        ),
        sa.CheckConstraint(
            sa.and_(
                col("kind").in_(KINDS),
                sa.or_(col("kind") == "features", col("project_id").is_(None)),
                col("version") >= 1,
                sa.or_(col("rolled_back_to").is_(None), col("rolled_back_to").between(1, col("version") - 1)),
                sa.func.jsonb_typeof(col("values")) == "object",
            ),
            name="hub_settings_check",
        ),
    )
    _hub_kinds(GLOBAL_KINDS)


def downgrade() -> None:
    blobs = sa.table("blobs", col("project_id"), col("kind"))
    op.execute(blobs.delete().where(blobs.c.project_id.is_(None), blobs.c.kind == "branding-image"))
    _hub_kinds(GLOBAL_KINDS_0036)
    op.drop_table("hub_settings")
