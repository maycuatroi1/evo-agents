"""Account OAuth: the sealed set of tokens of an account that signed in with OAuth."""

import sqlalchemy as sa
from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

col = sa.column


def upgrade() -> None:
    op.add_column("accounts", sa.Column("oauth_sealed", sa.LargeBinary(), nullable=True))
    op.add_column("accounts", sa.Column("oauth_nonce", sa.LargeBinary(), nullable=True))
    op.add_column("accounts", sa.Column("oauth_key_id", sa.Text(), nullable=True))
    op.create_check_constraint(
        "accounts_oauth_check",
        "accounts",
        sa.or_(
            sa.and_(col("oauth_sealed").is_(None), col("oauth_nonce").is_(None), col("oauth_key_id").is_(None)),
            sa.and_(
                col("oauth_sealed").is_not(None), col("oauth_nonce").is_not(None), col("oauth_key_id").is_not(None)
            ),
        ),
    )


def downgrade() -> None:
    op.drop_constraint("accounts_oauth_check", "accounts", type_="check")
    op.drop_column("accounts", "oauth_key_id")
    op.drop_column("accounts", "oauth_nonce")
    op.drop_column("accounts", "oauth_sealed")
