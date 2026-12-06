"""The fix proposals and the replacement probes of the weekly probe report."""

import sqlalchemy as sa
from alembic import op

revision = "0133"
down_revision = "0132"
branch_labels = None
depends_on = None

OPEN = ("open", "deferred")

col = sa.column


def upgrade() -> None:
    op.add_column("proposals", sa.Column("fix_of", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "proposals_fix_of_fkey", "proposals", "curator_changes", ["fix_of"], ["id"], ondelete="SET NULL"
    )
    op.create_index(
        "proposals_fix_open_key",
        "proposals",
        ["fix_of"],
        unique=True,
        postgresql_where=col("fix_of").is_not(None) & col("state").in_(OPEN),
    )
    op.add_column("findings", sa.Column("fix_of", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "findings_fix_of_fkey", "findings", "curator_changes", ["fix_of"], ["id"], ondelete="SET NULL"
    )
    op.add_column("curator_probes", sa.Column("replaces", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "curator_probes_replaces_fkey", "curator_probes", "curator_probes", ["replaces"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("curator_probes_replaces_fkey", "curator_probes", type_="foreignkey")
    op.drop_column("curator_probes", "replaces")
    op.drop_constraint("findings_fix_of_fkey", "findings", type_="foreignkey")
    op.drop_column("findings", "fix_of")
    op.drop_index("proposals_fix_open_key", table_name="proposals")
    op.drop_constraint("proposals_fix_of_fkey", "proposals", type_="foreignkey")
    op.drop_column("proposals", "fix_of")
