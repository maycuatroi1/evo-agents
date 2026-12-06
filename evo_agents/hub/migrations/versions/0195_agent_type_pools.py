"""A pool for each agent that has none."""

import sqlalchemy as sa
from alembic import op

revision = "0195"
down_revision = "0194"
branch_labels = None
depends_on = None

col = sa.column
pools = sa.table("worker_pools", col("id"), col("owner_id"), col("name", sa.Text()), col("agent_id"))
profiles = sa.table(
    "agent_profiles", col("id"), col("project_id"), col("handle", sa.Text()), col("created_by"), col("deleted_at")
)
served_by = sa.table("worker_pool_projects", col("pool_id"), col("project_id"))


def upgrade() -> None:
    pooled = sa.select(pools.c.agent_id).where(pools.c.agent_id.is_not(None))
    lacking = sa.and_(profiles.c.deleted_at.is_(None), profiles.c.id.not_in(pooled))
    made = sa.select(profiles.c.created_by, "agent-" + profiles.c.handle, profiles.c.id).where(lacking)
    added = op.get_bind().execute(
        sa.insert(pools).from_select(["owner_id", "name", "agent_id"], made).returning(pools.c.id, pools.c.agent_id)
    )
    for pool_id, agent_id in added.all():
        project = sa.select(profiles.c.project_id).where(profiles.c.id == agent_id).scalar_subquery()
        op.execute(sa.insert(served_by).values(pool_id=pool_id, project_id=project))


def downgrade() -> None:
    pass
