"""The requests to copy a secret to this hub from another one.

Revision ID: 0288
Revises: 0287
Create Date: 2026-12-04

Plan customer-hub-ops-from-cli, step 3. The names below are copies of ``evo_agents.hub.tables.areas.credentials`` as of
this revision, never imports, so a later change to them takes a new revision.

secret_transfers holds one row a request to copy a secret to this hub (``evo-agents hub secret copy``,
``evo_agents.hub.server.credentials.service.transfers``): ``token``, the random name of the request in URLs;
``owner_id``, the member who asked and whose secret it writes; ``name``, the secret's; ``project_id``, the project it
is bound to, NULL for a personal secret; ``source_url``, the hub the value comes from; ``public_key``, the X25519 key
the other hub seals the value to; ``sealed_key``, ``nonce`` and ``key_id``, its private key sealed under the hub's key,
NULL once the request is used or found expired; ``expires_at``, after which it is refused; ``used_at``, when it was
used, once; ``secret_id``, the secret it wrote. The table starts empty and no column of another table changes.

Going back drops the indexes, then the table.
"""

import sqlalchemy as sa
from alembic import op

revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None

TABLE = "secret_transfers"
TOKEN_KEY = f"{TABLE}_token_key"
OWNER_INDEX = f"{TABLE}_owner_idx"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("sealed_key", sa.LargeBinary(), nullable=True),
        sa.Column("nonce", sa.LargeBinary(), nullable=True),
        sa.Column("key_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("secret_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name=f"{TABLE}_owner_id_fkey"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["secret_id"], ["secrets.id"], ondelete="SET NULL", name=f"{TABLE}_secret_id_fkey"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
    )
    op.create_index(TOKEN_KEY, TABLE, ["token"], unique=True)
    op.create_index(OWNER_INDEX, TABLE, ["owner_id"])


def downgrade() -> None:
    op.drop_index(OWNER_INDEX, table_name=TABLE)
    op.drop_index(TOKEN_KEY, table_name=TABLE)
    op.drop_table(TABLE)
