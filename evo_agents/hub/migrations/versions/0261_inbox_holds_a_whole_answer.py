"""A run's inbox holds a whole answer: run_inbox.body up to 32 KiB."""

import sqlalchemy as sa
from alembic import op

revision = "0261"
down_revision = "0260"
branch_labels = None
depends_on = None

CHECK = "run_inbox_body_check"
MAX_INBOX_BYTES = 32 * 1024
OLD_MAX_BYTES = 8 * 1024
KEPT_CHARS = 2000  # going back: 2,000 characters are at most 8,000 bytes of UTF-8


def _bound(most: int) -> None:
    op.drop_constraint(CHECK, "run_inbox", type_="check")
    op.create_check_constraint(CHECK, "run_inbox", sa.func.octet_length(sa.column("body")).between(0, most))


def upgrade() -> None:
    _bound(MAX_INBOX_BYTES)


def downgrade() -> None:
    inbox = sa.table("run_inbox", sa.column("body"))
    longer = sa.func.octet_length(inbox.c.body) > OLD_MAX_BYTES
    op.execute(sa.update(inbox).where(longer).values(body=sa.func.left(inbox.c.body, KEPT_CHARS)))
    _bound(OLD_MAX_BYTES)
