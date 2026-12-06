"""A pool of each agent, and the placement of each agent."""

import sqlalchemy as sa
from alembic import op

revision = "0189"
down_revision = "0188"
branch_labels = None
depends_on = None

POOLS, PROFILES = "worker_pools", "agent_profiles"
NAME_CHECK = f"{POOLS}_name_check"
PLACEMENT_CHECK = f"{PROFILES}_placement_check"
col = sa.column
pools = sa.table(POOLS, col("id"), col("owner_id"), col("name", sa.Text()), col("agent_id"))
profiles = sa.table(
    PROFILES, col("id"), col("project_id"), col("handle", sa.Text()), col("created_by"), col("deleted_at")
)
served_by = sa.table("worker_pool_projects", col("pool_id"), col("project_id"))
workers = sa.table("workers", col("pool_id"))


def upgrade() -> None:
    op.add_column(POOLS, sa.Column("agent_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(f"{POOLS}_agent_id_fkey", POOLS, PROFILES, ["agent_id"], ["id"], ondelete="RESTRICT")
    op.create_index(
        f"{POOLS}_agent_key", POOLS, ["agent_id"], unique=True, postgresql_where=col("agent_id").is_not(None)
    )
    op.drop_constraint(NAME_CHECK, POOLS, type_="check")
    length = sa.func.char_length(col("name"))
    op.create_check_constraint(
        NAME_CHECK,
        POOLS,
        sa.or_(
            sa.and_(col("agent_id").is_(None), length.between(1, 40)),
            sa.and_(col("agent_id").is_not(None), length.between(7, 106)),
        ),
    )
    op.add_column(PROFILES, sa.Column("placement", sa.Text(), server_default="legacy", nullable=False))
    op.create_check_constraint(PLACEMENT_CHECK, PROFILES, col("placement").in_(["legacy", "pool"]))
    renamed = sa.func.left("pool-" + sa.func.substr(pools.c.name, 7), 40)
    members = sa.and_(sa.func.lower(pools.c.name).like("agent-%"), pools.c.agent_id.is_(None))
    op.execute(sa.update(pools).where(members).values(name=renamed))
    live = profiles.c.deleted_at.is_(None)
    made = sa.select(profiles.c.created_by, "agent-" + profiles.c.handle, profiles.c.id).where(live)
    op.execute(sa.insert(pools).from_select(["owner_id", "name", "agent_id"], made))
    served = sa.select(pools.c.id, profiles.c.project_id).join_from(pools, profiles, profiles.c.id == pools.c.agent_id)
    op.execute(sa.insert(served_by).from_select(["pool_id", "project_id"], served))


def downgrade() -> None:
    agents_pools = sa.select(pools.c.id).where(pools.c.agent_id.is_not(None))
    op.execute(sa.update(workers).where(workers.c.pool_id.in_(agents_pools)).values(pool_id=None))
    op.execute(sa.delete(pools).where(pools.c.agent_id.is_not(None)))
    op.drop_constraint(PLACEMENT_CHECK, PROFILES, type_="check")
    op.drop_column(PROFILES, "placement")
    op.drop_constraint(NAME_CHECK, POOLS, type_="check")
    op.create_check_constraint(NAME_CHECK, POOLS, sa.func.char_length(col("name")).between(1, 40))
    op.drop_index(f"{POOLS}_agent_key", table_name=POOLS)
    op.drop_constraint(f"{POOLS}_agent_id_fkey", POOLS, type_="foreignkey")
    op.drop_column(POOLS, "agent_id")
