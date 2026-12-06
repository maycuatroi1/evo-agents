"""Secrets of kind forge: a GitLab token of a project that only the hub's own process opens."""

import sqlalchemy as sa
from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None

KINDS_0011 = ("env", "git")
FORGE = "forge"
KINDS = (*KINDS_0011, FORGE)
KIND_CHECK = "secrets_kind_check"
URL_PREFIX_CHECK = "secrets_check1"  # (kind = 'git') = (url_prefix IS NOT NULL), as Postgres named it in 0011
FORGE_EXPIRES_CHECK = "secrets_forge_expires_check"

col = sa.column


def _kind_checks(kinds, url_prefix_kinds) -> None:
    op.drop_constraint(KIND_CHECK, "secrets", type_="check")
    op.drop_constraint(URL_PREFIX_CHECK, "secrets", type_="check")
    op.create_check_constraint(KIND_CHECK, "secrets", col("kind").in_(kinds))
    if len(url_prefix_kinds) == 1:
        has_prefix = col("kind") == url_prefix_kinds[0]
    else:
        has_prefix = col("kind").in_(url_prefix_kinds)
    op.create_check_constraint(URL_PREFIX_CHECK, "secrets", has_prefix == col("url_prefix").is_not(None))


def upgrade() -> None:
    _kind_checks(KINDS, ("git", FORGE))
    op.create_check_constraint(
        FORGE_EXPIRES_CHECK, "secrets", sa.or_(col("kind") != FORGE, col("expires_at").is_not(None))
    )


def downgrade() -> None:
    secrets = sa.table("secrets", col("kind"))
    op.execute(secrets.delete().where(secrets.c.kind == FORGE))
    op.drop_constraint(FORGE_EXPIRES_CHECK, "secrets", type_="check")
    _kind_checks(KINDS_0011, ("git",))
