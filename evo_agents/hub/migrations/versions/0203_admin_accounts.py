"""Hub admins by GitHub account, and where a market order came from."""

import sqlalchemy as sa
from alembic import op

revision = "0203"
down_revision = "0202"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("admin_login", sa.Text(), nullable=True))
    op.create_index("users_admin_login_key", "users", ["admin_login"], unique=True)
    op.add_column("market_orders", sa.Column("buyer_address", sa.Text(), nullable=True))
    op.create_index("market_orders_address_idx", "market_orders", ["buyer_address", "state"])


def downgrade() -> None:
    op.drop_index("market_orders_address_idx", table_name="market_orders")
    op.drop_column("market_orders", "buyer_address")
    op.drop_index("users_admin_login_key", table_name="users")
    op.drop_column("users", "admin_login")
