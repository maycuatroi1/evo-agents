"""The intakes of a project: one reading of vague context by a member's session."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0138"
down_revision = "0137"
branch_labels = None
depends_on = None

TABLE = "intakes"
STATUSES = ("open", "done")
MAX_NOTE_CHARS = 1000

col = sa.column


def _key(column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{TABLE}_{column}_fkey")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.BigInteger(), nullable=False),
        sa.Column("sources", postgresql.JSONB(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="open", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("outcome", postgresql.JSONB(), nullable=True),
        sa.Column("put_by", sa.BigInteger(), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        _key("project_id", "projects", "CASCADE"),
        _key("requested_by", "users", "RESTRICT"),
        _key("put_by", "users", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("project_id", "number", name=f"{TABLE}_number_key"),
        sa.CheckConstraint(
            sa.and_(
                col("number") >= 1,
                col("status").in_(STATUSES),
                sa.func.jsonb_typeof(col("sources")) == "array",
                sa.or_(
                    col("note").is_(None),
                    sa.func.char_length(sa.func.btrim(col("note"))).between(1, MAX_NOTE_CHARS),
                ),
                (col("status") == "done") == col("result").is_not(None),
                (col("status") == "done") == col("outcome").is_not(None),
                (col("status") == "done") == col("put_by").is_not(None),
                (col("status") == "done") == col("done_at").is_not(None),
            ),
            name=f"{TABLE}_check",
        ),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
