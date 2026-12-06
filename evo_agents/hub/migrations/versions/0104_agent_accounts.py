"""Secrets an agent profile owns: the env secrets of the accounts an admin gives an agent."""

import sqlalchemy as sa
from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = None
depends_on = None

OWNER_CHECK = "secrets_owner_check"
ENV_CHECK = "secrets_profile_env_check"
FKEY = "secrets_profile_id_fkey"
NAME_KEY = "secrets_profile_name_key"

col = sa.column


def upgrade() -> None:
    op.add_column("secrets", sa.Column("profile_id", sa.BigInteger()))
    op.alter_column("secrets", "owner_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_foreign_key(FKEY, "secrets", "agent_profiles", ["profile_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint(OWNER_CHECK, "secrets", (col("owner_id").is_(None)) != (col("profile_id").is_(None)))
    op.create_check_constraint(ENV_CHECK, "secrets", sa.or_(col("profile_id").is_(None), col("kind") == "env"))
    op.create_index(
        NAME_KEY,
        "secrets",
        ["profile_id", "name"],
        unique=True,
        postgresql_where=col("deleted_at").is_(None),
    )


def downgrade() -> None:
    secrets = sa.table("secrets", col("profile_id"))
    held = op.get_bind().execute(
        sa.select(sa.func.count()).select_from(secrets).where(secrets.c.profile_id.is_not(None))
    )
    count = held.scalar_one()
    if count:
        raise RuntimeError(
            f"cannot go back to schema 0103: {count} secret row(s) belong to agent profiles, which schema 0103 has no "
            "owner for; delete the agent accounts (the rows stay as deleted ones while a lease or run names them) or "
            "restore a backup taken before 0104"
        )
    op.drop_index(NAME_KEY, table_name="secrets")
    op.drop_constraint(ENV_CHECK, "secrets", type_="check")
    op.drop_constraint(OWNER_CHECK, "secrets", type_="check")
    op.drop_constraint(FKEY, "secrets", type_="foreignkey")
    op.alter_column("secrets", "owner_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_column("secrets", "profile_id")
