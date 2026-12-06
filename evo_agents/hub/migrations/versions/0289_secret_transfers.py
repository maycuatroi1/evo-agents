"""The requests to copy a secret to this hub from another one."""

import sqlalchemy as sa
from alembic import op

revision = "0289"
down_revision = "0288"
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
