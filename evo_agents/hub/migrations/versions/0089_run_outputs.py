"""The outputs of runs, their links to questions and chat messages, and a project's switch of tool images."""

import sqlalchemy as sa
from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None

SOURCES = ("sent", "tool", "outputs")
MAX_NAME_CHARS = 255
MAX_MEDIA_TYPE_CHARS = 255
MAX_CAPTION_CHARS = 2000
MAX_TOOL_CALL_CHARS = 200
MAX_FILE_BYTES = 200 * 1024 * 1024
SHA256 = "^[0-9a-f]{64}$"
CHAT_EVENT_KINDS_0051 = (
    "message",
    "reaction_added",
    "reaction_removed",
    "member_added",
    "member_removed",
    "image_changed",
)
MESSAGE_CHANGED = "message_changed"
CHAT_EVENT_KINDS = (*CHAT_EVENT_KINDS_0051, MESSAGE_CHANGED)

col = sa.column


def _chat_event_kinds(kinds) -> None:
    op.drop_constraint("chat_events_kind_check", "chat_events", type_="check")
    op.create_check_constraint("chat_events_kind_check", "chat_events", col("kind").in_(kinds))


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], ondelete="CASCADE", name=f"{table}_{column}_fkey")


def _stamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.add_column("projects", sa.Column("output_tool_images", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.create_table(
        "run_outputs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("tool_call_id", sa.Text(), nullable=True),
        _stamp("created_at"),
        _fk("run_outputs", "run_id", "runs.id"),
        _fk("run_outputs", "project_id", "projects.id"),
        sa.PrimaryKeyConstraint("id", name="run_outputs_pkey"),
        sa.UniqueConstraint("run_id", "sha256", name="run_outputs_run_id_sha256_key"),
        sa.CheckConstraint(
            sa.and_(
                col("source").in_(SOURCES),
                sa.func.char_length(col("name")).between(1, MAX_NAME_CHARS),
                sa.func.char_length(col("media_type")).between(3, MAX_MEDIA_TYPE_CHARS),
                col("size").between(0, MAX_FILE_BYTES),
                col("sha256").regexp_match(SHA256),
                sa.func.char_length(col("caption")).between(1, MAX_CAPTION_CHARS),
                sa.func.char_length(col("tool_call_id")).between(1, MAX_TOOL_CALL_CHARS),
            ),
            name="run_outputs_check",
        ),
    )
    op.create_index("run_outputs_sha256_idx", "run_outputs", ["sha256"])
    op.create_table(
        "run_output_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("output_id", sa.BigInteger(), nullable=False),
        sa.Column("decision_id", sa.BigInteger(), nullable=True),
        sa.Column("chat_message_id", sa.BigInteger(), nullable=True),
        _stamp("created_at"),
        _fk("run_output_links", "output_id", "run_outputs.id"),
        _fk("run_output_links", "decision_id", "decisions.id"),
        _fk("run_output_links", "chat_message_id", "chat_messages.id"),
        sa.PrimaryKeyConstraint("id", name="run_output_links_pkey"),
        sa.UniqueConstraint("output_id", "decision_id", name="run_output_links_decision_key"),
        sa.UniqueConstraint("output_id", "chat_message_id", name="run_output_links_message_key"),
        sa.CheckConstraint(
            sa.func.num_nonnulls(col("decision_id"), col("chat_message_id")) == 1, name="run_output_links_check"
        ),
    )
    op.create_index(
        "run_output_links_decision_idx",
        "run_output_links",
        ["decision_id"],
        postgresql_where=col("decision_id").is_not(None),
    )
    op.create_index(
        "run_output_links_message_idx",
        "run_output_links",
        ["chat_message_id"],
        postgresql_where=col("chat_message_id").is_not(None),
    )
    _chat_event_kinds(CHAT_EVENT_KINDS)


def downgrade() -> None:
    events = sa.table("chat_events", col("kind"))
    op.execute(sa.delete(events).where(events.c.kind == MESSAGE_CHANGED))
    _chat_event_kinds(CHAT_EVENT_KINDS_0051)
    op.drop_table("run_output_links")
    op.drop_table("run_outputs")
    op.drop_column("projects", "output_tool_images")
