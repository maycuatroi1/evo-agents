"""A dismissal of the review queue's five ontology rules."""

import sqlalchemy as sa
from alembic import op

revision = "0249"
down_revision = "0248"
branch_labels = None
depends_on = None

TABLE = "kg_review_dismissals"
CHECK = "kg_review_dismissals_check"
OLD_RULES = (
    "dangling_mention",
    "unmentioned_document",
    "cluster_without_knowledge",
    "possible_duplicate",
    "ambiguous_match",
    "bulk_noise",
    "conflicting_claim",
)
NEW_RULES = ("wrong_endpoint", "cardinality", "cycle", "duplicate_key", "missing_prop")
MAX_REASON_CHARS = 1000

col = sa.column


def _check(rules: tuple[str, ...]) -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(
        CHECK,
        TABLE,
        sa.and_(
            col("rule").in_(rules),
            sa.func.char_length(col("fingerprint")).between(1, 100),
            sa.func.char_length(sa.func.btrim(col("reason"))).between(1, MAX_REASON_CHARS),
        ),
    )


def upgrade() -> None:
    _check((*OLD_RULES, *NEW_RULES))


def downgrade() -> None:
    op.execute(sa.table(TABLE, col("rule")).delete().where(col("rule").in_(NEW_RULES)))
    _check(OLD_RULES)
