"""The choices of a finding of a BA document: srs_findings.options."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0225"
down_revision = "0224"
branch_labels = None
depends_on = None

FINDINGS = "srs_findings"
CHECK = "srs_findings_options_check"
MAX_OPTIONS = 4


def upgrade() -> None:
    op.add_column(
        FINDINGS,
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
    )
    options = sa.column("options")
    op.create_check_constraint(
        CHECK,
        FINDINGS,
        sa.and_(sa.func.jsonb_typeof(options) == "array", sa.func.jsonb_array_length(options) <= MAX_OPTIONS),
    )


def downgrade() -> None:
    op.drop_constraint(CHECK, FINDINGS, type_="check")
    op.drop_column(FINDINGS, "options")
