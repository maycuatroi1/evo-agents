"""Browser runs: runs.browser and workers.browser."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0118"
down_revision = "0117"
branch_labels = None
depends_on = None

CHECK = "workers_browser_check"


def upgrade() -> None:
    op.add_column("runs", sa.Column("browser", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("workers", sa.Column("browser", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(CHECK, "workers", sa.func.jsonb_typeof(sa.column("browser")) == "object")


def downgrade() -> None:
    op.drop_constraint(CHECK, "workers", type_="check")
    op.drop_column("workers", "browser")
    op.drop_column("runs", "browser")
