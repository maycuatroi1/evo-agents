"""The rules an agent proposes from a correction, and where each correction was read.

Revision ID: 0297
Revises: 0296
Create Date: 2026-12-04

Plan corrections-reach-every-run, step 3. The names below are copies of ``evo_agents.hub.rules`` as of this revision,
never imports, so a later change to them takes a new revision.

rules takes three columns, NULL on every rule before this revision: ``asked_of``, the person a proposed rule is shown
to (the one who made the correction), NULL once that person is gone; ``evidence``, the words of the correction it was
proposed from (1 to MAX_EVIDENCE_CHARS); and ``seen_in``, the project the correction was read in, which a personal
rule has too, NULL once that project is gone. rule_recurrences takes ``project_id``, the project a correction that said
an active rule again was read in, so the daily signal delivery.repeat_correction_rate counts each project's own.

Going back drops the four columns.
"""

import sqlalchemy as sa
from alembic import op

revision = "0297"
down_revision = "0296"
branch_labels = None
depends_on = None

MAX_EVIDENCE_CHARS = 1000  # evo_agents.hub.rules.MAX_EVIDENCE_CHARS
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
