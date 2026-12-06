"""The rules an agent proposes from a correction, and where each correction was read."""

import sqlalchemy as sa
from alembic import op

revision = "0297"
down_revision = "0296"
branch_labels = None
depends_on = None

MAX_EVIDENCE_CHARS = 1000
EVIDENCE_CHECK = "rules_evidence_check"

col = sa.column


def _key(table: str, column: str, target: str) -> None:
    op.create_foreign_key(f"{table}_{column}_fkey", table, target, [column], ["id"], ondelete="SET NULL")


def upgrade() -> None:
    op.add_column("rules", sa.Column("asked_of", sa.BigInteger(), nullable=True))
    op.add_column("rules", sa.Column("evidence", sa.Text(), nullable=True))
    op.add_column("rules", sa.Column("seen_in", sa.BigInteger(), nullable=True))
    _key("rules", "asked_of", "users")
    _key("rules", "seen_in", "projects")
    said = sa.func.char_length(sa.func.btrim(col("evidence"))).between(1, MAX_EVIDENCE_CHARS)
    op.create_check_constraint(EVIDENCE_CHECK, "rules", said)
    op.add_column("rule_recurrences", sa.Column("project_id", sa.BigInteger(), nullable=True))
    _key("rule_recurrences", "project_id", "projects")


def downgrade() -> None:
    op.drop_column("rule_recurrences", "project_id")
    op.drop_constraint(EVIDENCE_CHECK, "rules", type_="check")
    op.drop_column("rules", "seen_in")
    op.drop_column("rules", "evidence")
    op.drop_column("rules", "asked_of")
