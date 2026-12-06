"""The retries a release cycle made on its own before it stops to ask its owner."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0284"
down_revision = "0283"
branch_labels = None
depends_on = None

CYCLES = "release_cycles"
CHECK = f"{CYCLES}_retries_check"


def upgrade() -> None:
    op.add_column(
        CYCLES, sa.Column("retries", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False)
    )
    op.create_check_constraint(CHECK, CYCLES, sa.func.jsonb_typeof(sa.column("retries")) == "object")


def downgrade() -> None:
    op.drop_constraint(CHECK, CYCLES, type_="check")
    op.drop_column(CYCLES, "retries")
