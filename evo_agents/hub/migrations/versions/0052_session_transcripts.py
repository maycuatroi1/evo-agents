"""The transcripts of Claude Code and Codex sessions: an index per transcript file, and the parts its content came
in."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

MAX_SESSION_ID = 100
FILE_KEY = r"^(main|subagents(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}){1,5})$"
MAX_FILE_KEY = 512
RUNTIMES = ("claude-code", "codex")
MACHINE = r"^[A-Za-z0-9-]{1,40}$"
MAX_CWD = 4096
SHA256 = r"^[0-9a-f]{64}$"

col = sa.column


def _stamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _count(name: str, kind=sa.BigInteger) -> sa.Column:
    return sa.Column(name, kind(), server_default="0", nullable=False)


def upgrade() -> None:
    op.create_table(
        "session_transcripts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("runtime", sa.Text(), nullable=False),
        sa.Column("machine", sa.Text(), nullable=False),
        sa.Column("cwd", sa.Text(), nullable=True),
        sa.Column("label", postgresql.JSONB(), nullable=False),
        _count("source_bytes"),
        _count("lines"),
        _count("parts", sa.Integer),
        _count("size"),
        _count("raw_size"),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            sa.func.char_length(col("session_id")).between(1, MAX_SESSION_ID), name="session_transcripts_session_check"
        ),
        sa.CheckConstraint(
            sa.and_(sa.func.char_length(col("file")) <= MAX_FILE_KEY, col("file").regexp_match(FILE_KEY)),
            name="session_transcripts_file_check",
        ),
        sa.CheckConstraint(col("runtime").in_(RUNTIMES), name="session_transcripts_runtime_check"),
        sa.CheckConstraint(col("machine").regexp_match(MACHINE), name="session_transcripts_machine_check"),
        sa.CheckConstraint(sa.func.char_length(col("cwd")) <= MAX_CWD, name="session_transcripts_cwd_check"),
        sa.CheckConstraint(sa.func.jsonb_typeof(col("label")) == "object", name="session_transcripts_label_check"),
        sa.CheckConstraint(
            sa.and_(
                col("source_bytes") >= 0,
                col("lines") >= 0,
                col("parts") >= 0,
                col("size") >= 0,
                col("raw_size") >= 0,
            ),
            name="session_transcripts_counts_check",
        ),
        sa.CheckConstraint(col("sha256").regexp_match(SHA256), name="session_transcripts_sha256_check"),
        sa.CheckConstraint(col("updated_at") >= col("created_at"), name="session_transcripts_updated_check"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="session_transcripts_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="RESTRICT", name="session_transcripts_user_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="session_transcripts_pkey"),
        sa.UniqueConstraint("project_id", "session_id", "file", name="session_transcripts_file_key"),
    )
    op.create_index("session_transcripts_project_idx", "session_transcripts", ["project_id", "updated_at"])
    op.create_index("session_transcripts_updated_idx", "session_transcripts", ["updated_at"])
    op.create_table(
        "transcript_parts",
        sa.Column("transcript_id", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("source_start", sa.BigInteger(), nullable=False),
        sa.Column("source_end", sa.BigInteger(), nullable=False),
        sa.Column("first_line", sa.BigInteger(), nullable=False),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("raw_size", sa.BigInteger(), nullable=False),
        _stamp("created_at"),
        sa.CheckConstraint(col("seq") >= 1, name="transcript_parts_seq_check"),
        sa.CheckConstraint(
            sa.and_(col("source_start") >= 0, col("source_end") > col("source_start")),
            name="transcript_parts_source_check",
        ),
        sa.CheckConstraint(sa.and_(col("first_line") >= 1, col("lines") >= 1), name="transcript_parts_lines_check"),
        sa.CheckConstraint(col("sha256").regexp_match(SHA256), name="transcript_parts_sha256_check"),
        sa.CheckConstraint(sa.and_(col("size") >= 1, col("raw_size") >= 0), name="transcript_parts_size_check"),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["session_transcripts.id"],
            ondelete="CASCADE",
            name="transcript_parts_transcript_id_fkey",
        ),
        sa.PrimaryKeyConstraint("transcript_id", "seq", name="transcript_parts_pkey"),
        sa.UniqueConstraint("transcript_id", "source_start", name="transcript_parts_start_key"),
    )
    op.create_index("transcript_parts_sha256_idx", "transcript_parts", ["sha256"])


def downgrade() -> None:
    op.drop_index("transcript_parts_sha256_idx", table_name="transcript_parts")
    op.drop_table("transcript_parts")
    op.drop_index("session_transcripts_updated_idx", table_name="session_transcripts")
    op.drop_index("session_transcripts_project_idx", table_name="session_transcripts")
    op.drop_table("session_transcripts")
