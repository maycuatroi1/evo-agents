"""Agent packs: the packs of plugins an agent profile attaches, each pinned at a version of its plugin."""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

AXES = ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
DEFAULT_CHECK = "agent_profiles_default_check"
PACKS_CHECK = "agent_profiles_packs_check"
MAX_PACKS = 16

col = sa.column


def _jsonb(value) -> sa.Cast:
    return sa.cast(sa.literal(json.dumps(value, sort_keys=True)), JSONB)


def _default_check(*, packs: bool) -> None:
    held = [col("instructions") == "", col("permissions") == _jsonb({axis: {"mode": "all"} for axis in AXES})]
    if packs:
        held.append(col("packs") == _jsonb([]))
    op.create_check_constraint(DEFAULT_CHECK, "agent_profiles", sa.or_(~col("is_default"), sa.and_(*held)))


def upgrade() -> None:
    op.add_column("agent_profiles", sa.Column("packs", JSONB(), nullable=False, server_default="[]"))
    op.create_check_constraint(
        PACKS_CHECK,
        "agent_profiles",
        sa.case(  # the length of an array only: jsonb_array_length raises on anything else
            (sa.func.jsonb_typeof(col("packs")) == "array", sa.func.jsonb_array_length(col("packs")) <= MAX_PACKS),
            else_=sa.false(),
        ),
    )
    op.drop_constraint(DEFAULT_CHECK, "agent_profiles", type_="check")
    _default_check(packs=True)


def downgrade() -> None:
    op.drop_constraint(DEFAULT_CHECK, "agent_profiles", type_="check")
    op.drop_constraint(PACKS_CHECK, "agent_profiles", type_="check")
    op.drop_column("agent_profiles", "packs")
    _default_check(packs=False)
