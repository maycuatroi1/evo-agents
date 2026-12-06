"""What a merge approval is bound to: the head and the scope of its request."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0184"
down_revision = "0183"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("decisions", sa.Column("approval", postgresql.JSONB(none_as_null=True), nullable=True))
    op.create_check_constraint(
        "decisions_approval_check",
        "decisions",
        "approval IS NULL OR (jsonb_typeof(approval) = 'object'"
        " AND coalesce(jsonb_typeof(approval -> 'head'), '') = 'string')",
    )


def downgrade() -> None:
    op.drop_constraint("decisions_approval_check", "decisions", type_="check")
    op.drop_column("decisions", "approval")
