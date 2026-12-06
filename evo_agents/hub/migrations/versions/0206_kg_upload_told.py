"""When the hub told the sender of an upload and the project's admins how the flow after it ended."""

import sqlalchemy as sa
from alembic import op

revision = "0206"
down_revision = "0205"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kg_uploads", sa.Column("told_at", sa.DateTime(timezone=True), nullable=True))
    uploads = sa.table("kg_uploads", sa.column("told_at", sa.DateTime(timezone=True)))
    op.execute(sa.update(uploads).values(told_at=sa.func.now()))


def downgrade() -> None:
    op.drop_column("kg_uploads", "told_at")
