"""The deterministic facets of sessions and runs: what each transcript, digest or run log says, counted without a
model."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

KINDS = ("session", "run")
SOURCES = ("transcript", "digest", "run_log", "events")
MAX_SESSION_ID = 100
MAX_ERROR = 2000

col = sa.column


def _stamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    kind, source = col("kind"), col("source")
    op.create_table(
        "session_facets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("runtime", sa.Text(), nullable=True),
        sa.Column("label", postgresql.JSONB(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=True),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.CheckConstraint(kind.in_(KINDS), name="session_facets_kind_check"),
        sa.CheckConstraint(
            sa.or_(
                sa.and_(kind == "session", col("session_id").is_not(None), col("run_id").is_(None)),
                sa.and_(kind == "run", col("run_id").is_not(None)),
            ),
            name="session_facets_key_check",
        ),
        sa.CheckConstraint(sa.func.length(col("session_id")) <= MAX_SESSION_ID, name="session_facets_session_check"),
        sa.CheckConstraint(sa.or_(source.is_(None), source.in_(SOURCES)), name="session_facets_source_check"),
        sa.CheckConstraint(sa.and_(col("version") >= 0, col("attempts") >= 0), name="session_facets_counts_check"),
        sa.CheckConstraint(
            sa.or_(col("body").is_(None), sa.func.jsonb_typeof(col("body")) == "object"),
            name="session_facets_body_check",
        ),
        sa.CheckConstraint(sa.func.jsonb_typeof(col("summary")) == "object", name="session_facets_summary_check"),
        sa.CheckConstraint(sa.func.length(col("error")) <= MAX_ERROR, name="session_facets_error_check"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="session_facets_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="session_facets_run_id_fkey"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL", name="session_facets_user_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="session_facets_pkey"),
    )
    op.create_index(
        "session_facets_session_key",
        "session_facets",
        ["project_id", "session_id"],
        unique=True,
        postgresql_where=kind == "session",
    )
    op.create_index("session_facets_run_key", "session_facets", ["run_id"], unique=True, postgresql_where=kind == "run")
    op.create_index("session_facets_project_idx", "session_facets", ["project_id", "at"])


def downgrade() -> None:
    op.drop_index("session_facets_project_idx", table_name="session_facets")
    op.drop_index("session_facets_run_key", table_name="session_facets")
    op.drop_index("session_facets_session_key", table_name="session_facets")
    op.drop_table("session_facets")
