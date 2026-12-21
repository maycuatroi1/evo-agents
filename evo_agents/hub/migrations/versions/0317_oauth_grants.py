"""OAuth grants for /mcp: tokens of kind oauth, oauth_grants and their codes, access and refresh tokens.

Revision ID: 0317 (revises 0316)."""

import sqlalchemy as sa
from alembic import op

revision = "0317"
down_revision = "0316"
branch_labels = None
depends_on = None

TOKEN_KIND_CHECK = "tokens_kind_check"
TOKEN_KINDS_0166 = ("machine", "web", "worker", "run")
TOKEN_KINDS = (*TOKEN_KINDS_0166, "oauth")
SECRET_USES = ("code", "access", "refresh")


def upgrade() -> None:
    op.drop_constraint(TOKEN_KIND_CHECK, "tokens", type_="check")
    op.create_check_constraint(TOKEN_KIND_CHECK, "tokens", sa.column("kind").in_(TOKEN_KINDS))
    op.create_table(
        "oauth_grants",
        sa.Column("token_id", sa.BigInteger(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("client_name", sa.Text(), nullable=False),
        sa.Column("sink", sa.Text(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("code_challenge", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("token_id", name="oauth_grants_pkey"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="CASCADE", name="oauth_grants_token_id_fkey"),
    )
    op.create_table(
        "oauth_secrets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("token_id", sa.BigInteger(), nullable=False),
        sa.Column("use", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("spent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="oauth_secrets_pkey"),
        sa.UniqueConstraint("token_hash", name="oauth_secrets_token_hash_key"),
        sa.ForeignKeyConstraint(
            ["token_id"], ["oauth_grants.token_id"], ondelete="CASCADE", name="oauth_secrets_token_id_fkey"
        ),
        sa.CheckConstraint(sa.column("use").in_(SECRET_USES), name="oauth_secrets_use_check"),
    )
    op.create_index("oauth_secrets_token_id_idx", "oauth_secrets", ["token_id"])


def downgrade() -> None:
    tokens = sa.table("tokens", sa.column("id"), sa.column("kind"))
    if op.get_bind().execute(sa.select(tokens.c.id).where(tokens.c.kind == "oauth").limit(1)).first() is not None:
        raise RuntimeError(
            "a token of kind oauth is recorded: revision 0316 knows none, and audit rows keep the token, so going back "
            "would lose it; revoke those grants and delete their tokens first"
        )
    op.drop_index("oauth_secrets_token_id_idx", table_name="oauth_secrets")
    op.drop_table("oauth_secrets")
    op.drop_table("oauth_grants")
    op.drop_constraint(TOKEN_KIND_CHECK, "tokens", type_="check")
    op.create_check_constraint(TOKEN_KIND_CHECK, "tokens", sa.column("kind").in_(TOKEN_KINDS_0166))
