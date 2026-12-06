"""The starters of an agent profile: agent_profiles.starters."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0215"
down_revision = "0214"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_profiles", sa.Column("starters", JSONB(), nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("agent_profiles", "starters")
