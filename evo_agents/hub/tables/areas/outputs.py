"""Tables of run outputs, their links and the notices members mute."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    column,
    false,
    true,
)

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables.columns import fkey, id_column, stamp


def output_tables(metadata: MetaData, projects: Table) -> tuple[Table, Table]:
    projects.append_column(Column("output_tool_images", Boolean, nullable=False, server_default=true()))
    outputs = Table(
        "run_outputs",
        metadata,
        id_column(),
        Column("run_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("source", Text, nullable=False),
        Column("name", Text, nullable=False),
        Column("media_type", Text, nullable=False),
        Column("size", BigInteger, nullable=False),
        Column("sha256", Text, nullable=False),
        Column("caption", Text),
        Column("tool_call_id", Text),
        stamp("created_at"),
        Column("interactive", Boolean, nullable=False, server_default=false()),
        fkey("run_outputs", "run_id", "runs.id", ondelete="CASCADE"),
        fkey("run_outputs", "project_id", "projects.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="run_outputs_pkey"),
        UniqueConstraint("run_id", "sha256", name="run_outputs_run_id_sha256_key"),
    )
    Index("run_outputs_sha256_idx", outputs.c.sha256)
    links = Table(
        "run_output_links",
        metadata,
        id_column(),
        Column("output_id", BigInteger, nullable=False),
        Column("decision_id", BigInteger),
        Column("chat_message_id", BigInteger),
        stamp("created_at"),
        fkey("run_output_links", "output_id", "run_outputs.id", ondelete="CASCADE"),
        fkey("run_output_links", "decision_id", "decisions.id", ondelete="CASCADE"),
        fkey("run_output_links", "chat_message_id", "chat_messages.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="run_output_links_pkey"),
        UniqueConstraint("output_id", "decision_id", name="run_output_links_decision_key"),
        UniqueConstraint("output_id", "chat_message_id", name="run_output_links_message_key"),
    )
    Index("run_output_links_decision_idx", links.c.decision_id, postgresql_where=links.c.decision_id.is_not(None))
    Index(
        "run_output_links_message_idx",
        links.c.chat_message_id,
        postgresql_where=links.c.chat_message_id.is_not(None),
    )
    return outputs, links


def mute_table(metadata: MetaData) -> Table:
    return Table(
        "notification_mutes",
        metadata,
        Column("user_id", BigInteger, nullable=False),
        Column("notice_kind", Text, nullable=False),
        stamp("created_at"),
        fkey("notification_mutes", "user_id", "users.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("user_id", "notice_kind", name="notification_mutes_pkey"),
        CheckConstraint(column("notice_kind").in_(runs.MUTABLE_NOTICE_KINDS), name="notification_mutes_check"),
    )
