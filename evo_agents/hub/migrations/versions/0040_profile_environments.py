"""Environments: the eighth axis of an agent profile, and the environment of a plugin a run's agent runs in."""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

AXES_0030 = ("credential", "tool", "skill", "worker", "project", "model", "runtime")
AXES = (*AXES_0030, "environment")
AXIS = "environment"
PLUGIN_ENVIRONMENT = "^[a-z][a-z0-9-]{0,62}/[a-z][a-z0-9_-]{0,62}$"
DEFAULT_CHECK = "agent_profiles_default_check"

col = sa.column


def _all_access(axes: tuple[str, ...]) -> sa.Cast:
    return sa.cast(sa.literal(json.dumps({axis: {"mode": "all"} for axis in axes}, sort_keys=True)), JSONB)


def _default_check(axes: tuple[str, ...]) -> None:
    op.create_check_constraint(
        DEFAULT_CHECK,
        "agent_profiles",
        sa.or_(~col("is_default"), sa.and_(col("instructions") == "", col("permissions") == _all_access(axes))),
    )


def upgrade() -> None:
    op.drop_constraint(DEFAULT_CHECK, "agent_profiles", type_="check")
    profiles = sa.table("agent_profiles", col("permissions", JSONB))
    axis = sa.cast(sa.literal(json.dumps({AXIS: {"mode": "all"}})), JSONB)
    op.execute(
        profiles.update()
        .where(~profiles.c.permissions.has_key(AXIS))
        .values(permissions=profiles.c.permissions.concat(axis))
    )
    _default_check(AXES)
    op.add_column("runs", sa.Column("environment", sa.Text(), nullable=True))
    op.create_check_constraint("runs_environment_check", "runs", col("environment").regexp_match(PLUGIN_ENVIRONMENT))


def downgrade() -> None:
    op.drop_constraint("runs_environment_check", "runs", type_="check")
    op.drop_column("runs", "environment")
    op.drop_constraint(DEFAULT_CHECK, "agent_profiles", type_="check")
    profiles = sa.table("agent_profiles", col("permissions", JSONB))
    op.execute(
        profiles.update()
        .where(profiles.c.permissions.has_key(AXIS))
        .values(permissions=profiles.c.permissions.op("-")(sa.literal(AXIS)))
    )
    _default_check(AXES_0030)
