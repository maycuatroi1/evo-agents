"""The identity, page and login session of a login decision: decisions.login_identity_id, login_url, login_run_id.

Revision ID: 0316 (revises 0315)."""

import sqlalchemy as sa
from alembic import op

revision = "0316"
down_revision = "0315"
branch_labels = None
depends_on = None

TABLE = "decisions"
IDENTITY_KEY = "decisions_login_identity_id_fkey"
RUN_KEY = "decisions_login_run_id_fkey"
INDEX = "decisions_login_run_idx"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("login_identity_id", sa.BigInteger(), nullable=True))
    op.add_column(TABLE, sa.Column("login_url", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("login_run_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(IDENTITY_KEY, TABLE, "browser_identities", ["login_identity_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key(RUN_KEY, TABLE, "runs", ["login_run_id"], ["id"], ondelete="SET NULL")
    op.create_index(INDEX, TABLE, ["login_run_id"], postgresql_where=sa.column("login_run_id").is_not(None))


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_constraint(RUN_KEY, TABLE, type_="foreignkey")
    op.drop_constraint(IDENTITY_KEY, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "login_run_id")
    op.drop_column(TABLE, "login_url")
    op.drop_column(TABLE, "login_identity_id")
