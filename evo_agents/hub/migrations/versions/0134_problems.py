"""The problems of a project, kept as revisions, the problem a goal answers, and @builder's proposals of one."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0134"
down_revision = "0133"
branch_labels = None
depends_on = None

KINDS_0091 = ("branding", "features", "plugin_config", "agent", "policy", "goal")
PROBLEM = "problem"
KINDS = ("branding", "features", "plugin_config", "agent", "policy", PROBLEM, "goal")
STATES = ("pending", "applied", "rejected", "failed", "rolled_back")
MAX_SUMMARY_CHARS = 500
MAX_ERROR_CHARS = 2000
PROPOSAL_CHECK = "builder_proposals_check"
NOTICE = "builder_proposal"
PROBLEM_STATUSES = ("open", "solved", "dropped")
OPEN = "open"
MAX_STATEMENT_CHARS = 2000
MAX_TEXT_CHARS = 2000
MAX_REASON_CHARS = 1000
MAX_NOTE_CHARS = 1000
MAX_RANK = 10_000

col = sa.column


def _proposal_check(kinds) -> None:
    state = col("state")
    op.drop_constraint(PROPOSAL_CHECK, "builder_proposals", type_="check")
    op.create_check_constraint(
        PROPOSAL_CHECK,
        "builder_proposals",
        sa.and_(
            col("kind").in_(kinds),
            state.in_(STATES),
            sa.func.char_length(col("summary")).between(1, MAX_SUMMARY_CHARS),
            sa.func.char_length(col("error")) <= MAX_ERROR_CHARS,
            col("base_version") >= 0,
            (state == "pending") == col("decided_at").is_(None),
            (state == "pending") == col("decided_by").is_(None),
            state.in_(("applied", "rolled_back")) == col("applied_version").is_not(None),
            (state == "rolled_back") == col("rollback_version").is_not(None),
        ),
    )


def _key(table: str, column: str, target: str, ondelete: str | None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{table}_{column}_fkey")


def _said(name: str, most: int):
    return sa.func.char_length(sa.func.btrim(col(name))).between(1, most)


def _problems() -> None:
    op.create_table(
        "problems",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("problems", "project_id", "projects", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name="problems_pkey"),
        sa.UniqueConstraint("project_id", "number", name="problems_number_key"),
        sa.CheckConstraint(sa.and_(col("number") >= 1, col("revision") >= 1), name="problems_check"),
    )


def _revisions() -> None:
    name, status = "problem_revisions", col("status")
    op.create_table(
        name,
        sa.Column("problem_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("who", sa.Text(), nullable=False),
        sa.Column("when", sa.Text(), nullable=False),
        sa.Column("workaround", sa.Text(), nullable=False),
        sa.Column("metric", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key(name, "problem_id", "problems", "CASCADE"),
        _key(name, "owner_id", "users", "RESTRICT"),
        _key(name, "created_by", "users", "RESTRICT"),
        sa.PrimaryKeyConstraint("problem_id", "revision", name="problem_revisions_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("revision") >= 1,
                _said("statement", MAX_STATEMENT_CHARS),
                _said("who", MAX_TEXT_CHARS),
                _said("when", MAX_TEXT_CHARS),
                _said("workaround", MAX_TEXT_CHARS),
                sa.func.jsonb_typeof(col("metric", postgresql.JSONB)) == "object",
                col("rank").between(1, MAX_RANK),
                status.in_(PROBLEM_STATUSES),
                _said("close_reason", MAX_REASON_CHARS),
                (status == OPEN) == col("close_reason").is_(None),
                sa.func.char_length(col("note")).between(1, MAX_NOTE_CHARS),
            ),
            name="problem_revisions_check",
        ),
    )


def upgrade() -> None:
    _problems()
    _revisions()
    op.add_column("goal_revisions", sa.Column("problem_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("goal_revisions_problem_id_fkey", "goal_revisions", "problems", ["problem_id"], ["id"])
    _proposal_check(KINDS)


def downgrade() -> None:
    proposals = sa.table("builder_proposals", col("kind"))
    notifications = sa.table("notifications", col("notice_kind"), col("details", postgresql.JSONB))
    op.execute(
        notifications.delete().where(
            notifications.c.notice_kind == NOTICE, notifications.c.details["kind"].astext == PROBLEM
        )
    )
    op.execute(proposals.delete().where(proposals.c.kind == PROBLEM))
    _proposal_check(KINDS_0091)
    op.drop_constraint("goal_revisions_problem_id_fkey", "goal_revisions", type_="foreignkey")
    op.drop_column("goal_revisions", "problem_id")
    op.drop_table("problem_revisions")
    op.drop_table("problems")
