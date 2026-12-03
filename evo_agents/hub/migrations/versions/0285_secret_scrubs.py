"""The scrubs of leaked values.

Revision ID: 0285
Revises: 0284
Create Date: 2026-12-04

Plan secrets-stay-out-of-transcripts, step 5. The names below are copies of
``evo_agents.hub.tables.areas.credentials`` as of this revision, never imports, so a later change to them takes a new
revision.

secret_scrubs holds one row each ``evo-agents hub secret scrub`` of a project: ``requested_by``, the member who asked;
``value_sha256``, the first 8 hex digits of the SHA-256 of the value, never more of it; ``counts``, the rows masked by
kind; ``kg_build_id``, the build of the project's graph it queued, NULL when none was; ``state``, where its transcript
scan is (scanning, done, failed); ``sealed``, ``nonce`` and ``key_id``, the value sealed for the scan job, NULL once
the scan ended; ``sessions``, the ids of the sessions whose transcripts hold the value, NULL until the scan is done;
``error``, why a scan failed; ``scanned_at``, when it ended. The table starts empty and no column of another table
changes.

Going back drops the index, then the table.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0285"
down_revision = "0284"
branch_labels = None
depends_on = None

TABLE = "secret_scrubs"
STATES = ("scanning", "done", "failed")  # evo_agents.hub.tables.areas.credentials.SCRUB_STATES
PROJECT_INDEX = f"{TABLE}_project_idx"

col = sa.column


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("requested_by", sa.BigInteger(), nullable=False),
        sa.Column("value_sha256", sa.Text(), nullable=False),
        sa.Column("counts", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("kg_build_id", sa.BigInteger(), nullable=True),
        sa.Column("state", sa.Text(), server_default="scanning", nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=True),
        sa.Column("nonce", sa.LargeBinary(), nullable=True),
        sa.Column("key_id", sa.Text(), nullable=True),
        sa.Column("sessions", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT", name=f"{TABLE}_requested_by_fkey"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(col("state").in_(STATES), name=f"{TABLE}_state_check"),
        sa.CheckConstraint(sa.func.length(col("value_sha256")) == 8, name=f"{TABLE}_value_sha256_check"),
    )
    op.create_index(PROJECT_INDEX, TABLE, ["project_id", "id"])


def downgrade() -> None:
    op.drop_index(PROJECT_INDEX, table_name=TABLE)
    op.drop_table(TABLE)
