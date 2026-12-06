"""The Curator's changes of knowledge.yaml sources: the kind kg_source and what a pull request does to
knowledge.yaml."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None

CHANGE_KINDS_0056 = (
    "docs",
    "memory",
    "test_add",
    "fix",
    "refactor",
    "lint",
    "skill",
    "cli",
    "release_prep",
    "feature",
    "api_change",
    "schema_change",
    "global_config",
    "dependency_major",
    "operation",
    "test_loosen",
    "verify_change",
    "ci_change",
    "credentials",
    "curator_rules",
    "revert",
)
NEW_KINDS = ("kg_source",)
CHANGE_KINDS = (*CHANGE_KINDS_0056, *NEW_KINDS)

col = sa.column


def _proposal_kinds(kinds) -> None:
    op.create_check_constraint("proposals_kind_check", "proposals", col("kind").in_(kinds))


def upgrade() -> None:
    op.drop_constraint("proposals_kind_check", "proposals", type_="check")
    _proposal_kinds(CHANGE_KINDS)
    op.add_column("curator_changes", sa.Column("knowledge", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        "curator_changes_knowledge_check", "curator_changes", sa.func.jsonb_typeof(col("knowledge")) == "object"
    )


def downgrade() -> None:
    proposals = sa.table("proposals", col("id"), col("kind"), col("duplicate_of"))
    new = sa.select(proposals.c.id).where(proposals.c.kind.in_(NEW_KINDS))
    op.execute(proposals.delete().where(proposals.c.duplicate_of.in_(new)))
    op.execute(proposals.delete().where(proposals.c.kind.in_(NEW_KINDS)))
    op.drop_constraint("curator_changes_knowledge_check", "curator_changes", type_="check")
    op.drop_column("curator_changes", "knowledge")
    op.drop_constraint("proposals_kind_check", "proposals", type_="check")
    _proposal_kinds(CHANGE_KINDS_0056)
