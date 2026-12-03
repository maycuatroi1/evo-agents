"""The results of the acceptance criteria of use cases: srs_acceptance_results.

Revision ID: 0285
Revises: 0284
Create Date: 2026-12-04

Plan delivered-means-verified, step 1. Each row is one result of a criterion (ac1 and up, read from a use case's
expectation as one version has it): the version and the criterion's id it was recorded on, the digest and the words of
the criterion then, the outcome (passed or failed, which carry at least one piece of evidence; waived, which carries a
reason as its note; or cleared), the evidence as a JSON array (a URL, a file of the hub's blob store or an output of a
run), the environment, a note, the member who recorded it and the run whose agent did. No row exists before this
revision, so nothing is filled.

Going back drops the table, with every result and its evidence; the files the evidence names stay in the blob store.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0285"
down_revision = "0284"
branch_labels = None
depends_on = None

RESULTS = "srs_acceptance_results"
OUTCOMES = ("passed", "failed", "waived", "cleared")

col = sa.column


def _key(column: str, target: str, *, ondelete: str):
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{RESULTS}_{column}_fkey")


def upgrade() -> None:
    evidence = col("evidence")
    op.create_table(
        RESULTS,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("criterion", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("words", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("environment", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("recorded_by", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("document_id", "srs_documents", ondelete="CASCADE"),
        _key("item_id", "srs_items", ondelete="CASCADE"),
        _key("version_id", "srs_versions", ondelete="CASCADE"),
        _key("recorded_by", "users", ondelete="RESTRICT"),
        _key("run_id", "runs", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"{RESULTS}_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("outcome").in_(OUTCOMES),
                col("criterion").op("~")("^ac[1-9][0-9]{0,3}$"),
                sa.func.jsonb_typeof(evidence) == "array",
                sa.or_(col("outcome").notin_(("passed", "failed")), sa.func.jsonb_array_length(evidence) >= 1),
                sa.or_(col("outcome") != "waived", col("note") != ""),
            ),
            name=f"{RESULTS}_check",
        ),
    )
    op.create_index(f"{RESULTS}_item_idx", RESULTS, ["item_id", "digest", "id"])
    op.create_index(f"{RESULTS}_document_idx", RESULTS, ["document_id", "id"])
    op.create_index(f"{RESULTS}_run_idx", RESULTS, ["run_id"])


def downgrade() -> None:
    op.drop_table(RESULTS)
