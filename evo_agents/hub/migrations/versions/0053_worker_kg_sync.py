"""What a worker on duty for a night shift last did to keep the project's knowledge graph fresh."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

CHECK = "workers_kg_sync_check"


def upgrade() -> None:
    op.add_column("workers", sa.Column("kg_sync", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(CHECK, "workers", sa.func.jsonb_typeof(sa.column("kg_sync")) == "object")


def downgrade() -> None:
    op.drop_constraint(CHECK, "workers", type_="check")
    op.drop_column("workers", "kg_sync")
