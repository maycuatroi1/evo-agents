"""The language a repo the guard checks declares."""

import sqlalchemy as sa
from alembic import op

revision = "0295"
down_revision = "0294"
branch_labels = None
depends_on = None

TARGETS = "guard_targets"
CHECK = f"{TARGETS}_language_check"
EVO_AGENTS = "github.com/maycuatroi1/evo-agents"


def upgrade() -> None:
    op.add_column(TARGETS, sa.Column("language", sa.Text(), nullable=True))
    op.create_check_constraint(CHECK, TARGETS, sa.column("language").in_(["en"]))
    targets = sa.table(TARGETS, sa.column("pattern", sa.Text()), sa.column("language", sa.Text()))
    op.execute(targets.update().where(targets.c.pattern == EVO_AGENTS).values(language="en"))


def downgrade() -> None:
    op.drop_constraint(CHECK, TARGETS, type_="check")
    op.drop_column(TARGETS, "language")
