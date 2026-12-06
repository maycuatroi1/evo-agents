"""Plugin projects: which projects enabled which installed plugin with which permissions granted, the versions of each
layer of a plugin's config, a run's own layer, and the plugins a run ran with."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

PERMISSIONS = (
    "runs:read",
    "runs:dispatch",
    "chats:read",
    "chats:write",
    "plans:read",
    "memories:read",
    "notifications:send",
)
DIGEST = "^sha256:[0-9a-f]{64}$"

col = sa.column


def _stamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _object(name: str) -> sa.ColumnElement:
    return sa.func.jsonb_typeof(col(name)) == "object"


def _create_project_plugins() -> None:
    op.create_table(
        "project_plugins",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("plugin_id", sa.BigInteger(), nullable=False),
        sa.Column("permissions", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("enabled_by", sa.BigInteger(), nullable=False),
        _stamp("enabled_at"),
        sa.Column("granted_by", sa.BigInteger(), nullable=False),
        _stamp("granted_at"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="RESTRICT", name="project_plugins_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["plugin_id"], ["plugins.id"], ondelete="CASCADE", name="project_plugins_plugin_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["enabled_by"], ["users.id"], ondelete="RESTRICT", name="project_plugins_enabled_by_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"], ["users.id"], ondelete="RESTRICT", name="project_plugins_granted_by_fkey"
        ),
        sa.PrimaryKeyConstraint("project_id", "plugin_id", name="project_plugins_pkey"),
        sa.CheckConstraint(
            col("permissions").op("<@")(postgresql.array(PERMISSIONS, type_=sa.Text())),
            name="project_plugins_permissions_check",
        ),
    )
    op.create_index("project_plugins_plugin_idx", "project_plugins", ["plugin_id", "project_id"])


def _create_configs() -> None:
    op.create_table(
        "plugin_configs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("plugin_id", sa.BigInteger(), nullable=False),
        sa.Column("layer", sa.Text(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("profile_id", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("values", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("secrets", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("rolled_back_to", sa.Integer(), nullable=True),
        sa.Column("changed_by", sa.BigInteger(), nullable=False),
        _stamp("changed_at"),
        sa.ForeignKeyConstraint(
            ["plugin_id"], ["plugins.id"], ondelete="CASCADE", name="plugin_configs_plugin_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="RESTRICT", name="plugin_configs_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["agent_profiles.id"], ondelete="RESTRICT", name="plugin_configs_profile_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], ondelete="RESTRICT", name="plugin_configs_changed_by_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="plugin_configs_pkey"),
        sa.UniqueConstraint(
            "plugin_id",
            "layer",
            "project_id",
            "profile_id",
            "version",
            name="plugin_configs_version_key",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            sa.or_(
                sa.and_(col("layer") == "instance", col("project_id").is_(None), col("profile_id").is_(None)),
                sa.and_(col("layer") == "project", col("project_id").is_not(None), col("profile_id").is_(None)),
                sa.and_(col("layer") == "agent", col("project_id").is_not(None), col("profile_id").is_not(None)),
            ),
            name="plugin_configs_layer_check",
        ),
        sa.CheckConstraint(
            sa.and_(
                col("version") >= 1,
                sa.or_(col("rolled_back_to").is_(None), col("rolled_back_to").between(1, col("version") - 1)),
                _object("values"),
                _object("secrets"),
            ),
            name="plugin_configs_check",
        ),
    )


def _create_run_plugins() -> None:
    op.add_column("runs", sa.Column("plugin_config", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_check_constraint(
        "runs_plugin_config_check", "runs", sa.or_(col("plugin_config").is_(None), _object("plugin_config"))
    )
    op.create_table(
        "run_plugins",
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("plugin_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("config_digest", sa.Text(), nullable=False),
        _stamp("recorded_at"),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="run_plugins_run_id_fkey"),
        sa.ForeignKeyConstraint(
            ["plugin_id", "version"],
            ["plugin_versions.plugin_id", "plugin_versions.version"],
            ondelete="RESTRICT",
            name="run_plugins_version_fkey",
        ),
        sa.PrimaryKeyConstraint("run_id", "plugin_id", name="run_plugins_pkey"),
        sa.CheckConstraint(col("config_digest").regexp_match(DIGEST), name="run_plugins_digest_check"),
    )


def upgrade() -> None:
    _create_project_plugins()
    _create_configs()
    _create_run_plugins()


def downgrade() -> None:
    op.drop_table("run_plugins")
    op.drop_constraint("runs_plugin_config_check", "runs", type_="check")
    op.drop_column("runs", "plugin_config")
    op.drop_table("plugin_configs")
    op.drop_index("project_plugins_plugin_idx", table_name="project_plugins")
    op.drop_table("project_plugins")
