"""The decisions writers take on a project's knowledge graph, and the proposals agents make."""

import sqlalchemy as sa
from alembic import op

revision = "0142"
down_revision = "0141"
branch_labels = None
depends_on = None

DECISIONS = "kg_decisions"
EVENTS = "kg_decision_events"
KINDS = ("deprecate", "merge", "link")
STATES = ("proposed", "active", "rejected", "undone")
ACTIONS = ("propose", "decide", "accept", "reject", "undo")
MAX_REASON_CHARS = 1000
MAX_REF_CHARS = 1000

col = sa.column


def _key(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{table}_{column}_fkey")


def _ref(name: str):
    return sa.func.char_length(col(name)).between(1, MAX_REF_CHARS)


def _shape():
    rel, dst = col("rel"), col("dst")
    edge = sa.and_(rel.is_not(None), dst.is_not(None), _ref("rel"), _ref("dst"))
    return sa.or_(
        sa.and_(col("kind") == "deprecate", sa.or_(sa.and_(rel.is_(None), dst.is_(None)), edge)),
        sa.and_(col("kind") == "merge", rel.is_(None), dst.is_not(None), _ref("dst"), dst != col("src")),
        sa.and_(col("kind") == "link", edge),
    )


def upgrade() -> None:
    op.create_table(
        DECISIONS,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("src", sa.Text(), nullable=False),
        sa.Column("rel", sa.Text(), nullable=True),
        sa.Column("dst", sa.Text(), nullable=True),
        _key(DECISIONS, "project_id", "projects", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=f"{DECISIONS}_pkey"),
        sa.UniqueConstraint("project_id", "number", name=f"{DECISIONS}_project_id_number_key"),
        sa.CheckConstraint(
            sa.and_(col("number") >= 1, col("kind").in_(KINDS), col("state").in_(STATES), _ref("src"), _shape()),
            name=f"{DECISIONS}_check",
        ),
    )
    op.create_table(
        EVENTS,
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("rev", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("build_id", sa.BigInteger(), nullable=True),
        _key(EVENTS, "project_id", "projects", ondelete="CASCADE"),
        _key(EVENTS, "decision_id", DECISIONS, ondelete="CASCADE"),
        _key(EVENTS, "actor_id", "users", ondelete="RESTRICT"),
        _key(EVENTS, "build_id", "kg_builds", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("project_id", "rev", name=f"{EVENTS}_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("rev") >= 1,
                col("action").in_(ACTIONS),
                sa.func.char_length(sa.func.btrim(col("reason"))).between(1, MAX_REASON_CHARS),
            ),
            name=f"{EVENTS}_check",
        ),
    )
    op.create_index(f"{EVENTS}_decision_idx", EVENTS, ["decision_id"])


def downgrade() -> None:
    op.drop_table(EVENTS)
    op.drop_table(DECISIONS)
