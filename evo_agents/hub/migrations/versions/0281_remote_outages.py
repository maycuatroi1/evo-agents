"""The outages of Git remotes.

Revision ID: 0281
Revises: 0280
Create Date: 2026-12-03

Plan runs-survive-bad-machines, step 1. The names below are copies of ``evo_agents.hub.tables.areas.workers`` as of this
revision, never imports, so a later change to them takes a new revision.

remote_outages holds one row an outage of a Git remote: ``host``, the host of the remote (git.northwind.test);
``kind``, what failed (tls, dns, route, timeout, refused, other); ``error``, the line of the failure with its secrets
masked, cut to 500 characters; ``since``, when the hub opened it; ``last_probe_at`` and ``probe_error``, when a worker
last probed the host and what that probe said, NULL before the first probe or after one that passed; ``notified_at``,
when the hub sent the notice of the outage; ``ended_at``, when the remote came back, NULL while the outage is open. A
host has at most one open outage (``remote_outages_open_key``). The table starts empty and no column of another table
changes.

Going back drops the indexes, then the table.
"""

import sqlalchemy as sa
from alembic import op

revision = "0281"
down_revision = "0280"
branch_labels = None
depends_on = None

TABLE = "remote_outages"
KINDS = (
    "tls",
    "dns",
    "route",
    "timeout",
    "refused",
    "other",
)  # evo_agents.hub.tables.areas.workers.REMOTE_OUTAGE_KINDS
OPEN_KEY = f"{TABLE}_open_key"
ENDED_INDEX = f"{TABLE}_ended_at_idx"

col = sa.column


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("since", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_probe_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("probe_error", sa.Text(), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(col("kind").in_(KINDS), name=f"{TABLE}_kind_check"),
    )
    op.create_index(OPEN_KEY, TABLE, ["host"], unique=True, postgresql_where=col("ended_at").is_(None))
    op.create_index(ENDED_INDEX, TABLE, ["ended_at"])


def downgrade() -> None:
    op.drop_index(ENDED_INDEX, table_name=TABLE)
    op.drop_index(OPEN_KEY, table_name=TABLE)
    op.drop_table(TABLE)
