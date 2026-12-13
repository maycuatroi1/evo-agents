"""The sandbox flag of projects, agents, systems, org seats and documents, a member's Show sandbox, and archived docs.

Revision ID: 0307 (revises 0306). Columns only: an api of 0306 never reads them."""

import sqlalchemy as sa
from alembic import op

revision = "0307"
down_revision = "0306"
branch_labels = None
depends_on = None

FLAGGED = ("projects", "agent_profiles", "agent_systems", "org_seats", "docs_documents")
DOCS = "docs_documents"


def _by(table: str, column: str) -> None:
    op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True))
    op.create_foreign_key(f"{table}_{column}_fkey", table, "users", [column], ["id"], ondelete="SET NULL")


def upgrade() -> None:
    for table in FLAGGED:
        op.add_column(table, sa.Column("sandboxed_at", sa.DateTime(timezone=True), nullable=True))
        _by(table, "sandboxed_by")
    op.add_column(DOCS, sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    _by(DOCS, "archived_by")
    op.add_column("users", sa.Column("show_sandbox", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("users", "show_sandbox")
    op.drop_constraint(f"{DOCS}_archived_by_fkey", DOCS, type_="foreignkey")
    op.drop_column(DOCS, "archived_by")
    op.drop_column(DOCS, "archived_at")
    for table in FLAGGED:
        op.drop_constraint(f"{table}_sandboxed_by_fkey", table, type_="foreignkey")
        op.drop_column(table, "sandboxed_by")
        op.drop_column(table, "sandboxed_at")
