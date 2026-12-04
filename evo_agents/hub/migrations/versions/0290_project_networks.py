"""The networks of a project, and what a worker's daemon last found of them.

Revision ID: 0290
Revises: 0289
Create Date: 2026-12-04

Plan workers-know-their-networks, step 1. The names below are copies of ``evo_agents.hub.tables.areas.workers`` as of
this revision, never imports, so a later change to them takes a new revision.

project_networks holds the networks an admin of a project declared: ``name``, unique in the project (a-z, 0-9, '.',
'_', '-', at most 40 characters, starting with a letter or digit); ``targets``, a JSON array of host:port strings a
worker's daemon probes with a TCP connection; ``is_default``, whether every run of the project needs the network;
``updated_by`` and ``updated_at``, who set it last and when; ``unreached_notified_at``, when the hub told the project's
admins that a run queued needing the network and no ready node of its pool reached it (notice ``network_unreached``),
NULL while no such outage was told. The table starts empty.

workers gains ``networks``: what the hub took of the probes of those networks the worker's last heartbeat reported, one
JSON object a network. Every row this revision finds gets ``[]``, none, so no worker has a net=<name> label and every
run is placed as before.

Going back drops the column, then the table.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0290"
down_revision = "0289"
branch_labels = None
depends_on = None

TABLE = "project_networks"
NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,39}$"  # evo_agents.hub.tables.areas.workers.NETWORK_NAME_PATTERN


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("targets", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("unreached_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{TABLE}_updated_by_fkey"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("project_id", "name", name=f"{TABLE}_project_id_name_key"),
        sa.CheckConstraint(sa.column("name").regexp_match(NAME_PATTERN), name=f"{TABLE}_name_check"),
        sa.CheckConstraint("jsonb_typeof(targets) = 'array'", name=f"{TABLE}_targets_check"),
    )
    op.add_column(
        "workers",
        sa.Column("networks", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("workers", "networks")
    op.drop_table(TABLE)
