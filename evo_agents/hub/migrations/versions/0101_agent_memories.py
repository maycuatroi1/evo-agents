"""The memories of agent profiles, and where each memory revision came from."""

import sqlalchemy as sa
from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None

SHARED = ("project", "reference")
OWNED = ("user", "feedback")
PROVENANCE = (
    ("run_id", sa.BigInteger()),
    ("profile_id", sa.BigInteger()),
    ("profile_version", sa.Integer()),
    ("origin_id", sa.BigInteger()),
    ("hop", sa.SmallInteger()),
    ("chat_id", sa.BigInteger()),
    ("chat_message_id", sa.BigInteger()),
)

col = sa.column


def _keys(*, agents: bool) -> None:
    where = col("scope") == "project"
    if agents:
        where = sa.and_(where, col("profile_id").is_(None))
    op.create_index(
        "memories_shared_key",
        "memories",
        ["project_id", "location", "name"],
        unique=True,
        postgresql_where=sa.and_(where, col("type").in_(SHARED)),
    )
    op.create_index(
        "memories_owned_key",
        "memories",
        ["owner_id", "project_id", "location", "name"],
        unique=True,
        postgresql_where=sa.and_(where, col("type").in_(OWNED)),
    )


def _drop_keys() -> None:
    op.drop_index("memories_owned_key", table_name="memories")
    op.drop_index("memories_shared_key", table_name="memories")


def upgrade() -> None:
    op.add_column("memories", sa.Column("profile_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "memories_profile_id_fkey", "memories", "agent_profiles", ["profile_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_check_constraint(
        "memories_agent_scope", "memories", sa.or_(col("profile_id").is_(None), col("scope") == "project")
    )
    _drop_keys()
    _keys(agents=True)
    op.create_index(
        "memories_agent_key",
        "memories",
        ["profile_id", "location", "name"],
        unique=True,
        postgresql_where=col("profile_id").is_not(None),
    )
    for name, kind in PROVENANCE:
        op.add_column("memory_revisions", sa.Column(name, kind, nullable=True))
    op.create_foreign_key(
        "memory_revisions_profile_fkey",
        "memory_revisions",
        "agent_profile_versions",
        ["profile_id", "profile_version"],
        ["profile_id", "version"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "memory_revisions_origin_id_fkey", "memory_revisions", "users", ["origin_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index(
        "memory_revisions_run_idx",
        "memory_revisions",
        ["run_id", "memory_id"],
        postgresql_where=col("run_id").is_not(None),
    )


def downgrade() -> None:
    op.drop_index("memory_revisions_run_idx", table_name="memory_revisions")
    op.drop_constraint("memory_revisions_origin_id_fkey", "memory_revisions", type_="foreignkey")
    op.drop_constraint("memory_revisions_profile_fkey", "memory_revisions", type_="foreignkey")
    for name, _ in reversed(PROVENANCE):
        op.drop_column("memory_revisions", name)
    memories = sa.table("memories", col("profile_id"))
    op.execute(sa.delete(memories).where(memories.c.profile_id.is_not(None)))
    op.drop_index("memories_agent_key", table_name="memories")
    _drop_keys()
    _keys(agents=False)
    op.drop_constraint("memories_agent_scope", "memories", type_="check")
    op.drop_constraint("memories_profile_id_fkey", "memories", type_="foreignkey")
    op.drop_column("memories", "profile_id")
