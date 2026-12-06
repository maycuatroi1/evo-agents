"""A worker holds up to 16 runs at once, and its owner changes its slots after it joined."""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

MAX_SLOTS = 16
OLD_MAX_SLOTS = 8

col = sa.column
BOUNDS = (("workers", "slots", 1), ("workers", "free_slots", 0), ("worker_pairings", "slots", 1))


def _bound(high: int) -> None:
    for table, column, low in BOUNDS:
        name = f"{table}_{column}_check"
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, col(column).between(low, high))


def upgrade() -> None:
    _bound(MAX_SLOTS)


def downgrade() -> None:
    workers = sa.table("workers", col("id"), col("slots"), col("free_slots"), col("revoked_at"))
    pairings = sa.table("worker_pairings", col("id"), col("slots"), col("used_at"), col("expires_at"))
    conn = op.get_bind()
    live_workers = (
        sa.select(workers.c.id)
        .where(workers.c.revoked_at.is_(None), workers.c.slots > OLD_MAX_SLOTS)
        .order_by(workers.c.id)
    )
    live_pairings = (
        sa.select(pairings.c.id)
        .where(pairings.c.used_at.is_(None), pairings.c.expires_at > sa.func.now(), pairings.c.slots > OLD_MAX_SLOTS)
        .order_by(pairings.c.id)
    )
    held = [f"worker {i}" for i in conn.execute(live_workers).scalars()]
    held += [f"pairing {i}" for i in conn.execute(live_pairings).scalars()]
    if held:
        raise RuntimeError(
            f"schema 0025 holds a worker to {OLD_MAX_SLOTS} slots, and {', '.join(held)} "
            f"{'has' if len(held) == 1 else 'have'} more: set each worker to {OLD_MAX_SLOTS} slots or fewer "
            "(PATCH /v1/workers/{id}) and let each pairing expire, then go back again"
        )
    op.execute(workers.update().where(workers.c.slots > OLD_MAX_SLOTS).values(slots=OLD_MAX_SLOTS))
    op.execute(pairings.update().where(pairings.c.slots > OLD_MAX_SLOTS).values(slots=OLD_MAX_SLOTS))
    op.execute(workers.update().where(workers.c.free_slots > OLD_MAX_SLOTS).values(free_slots=OLD_MAX_SLOTS))
    _bound(OLD_MAX_SLOTS)
