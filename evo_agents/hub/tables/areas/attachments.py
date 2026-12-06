"""Tables of the files people attach to run and chat messages."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Identity,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    func,
)

from evo_agents.hub.tables.columns import fkey


def attachment_tables(metadata: MetaData) -> tuple[Table, Table]:
    files = Table(
        "attachments",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("uploaded_by", BigInteger, nullable=False),
        Column("run_id", BigInteger),
        Column("chat_id", BigInteger),
        Column("name", Text, nullable=False),
        Column("media_type", Text, nullable=False),
        Column("size", BigInteger, nullable=False),
        Column("sha256", Text, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("inbox_id", BigInteger),
        Column("chat_message_id", BigInteger),
        fkey("attachments", "uploaded_by", "users.id", ondelete="CASCADE"),
        fkey("attachments", "run_id", "runs.id", ondelete="CASCADE"),
        fkey("attachments", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("attachments", "inbox_id", "run_inbox.id", ondelete="CASCADE"),
        fkey("attachments", "chat_message_id", "chat_messages.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="attachments_pkey"),
    )
    Index("attachments_sha256_idx", files.c.sha256)
    Index("attachments_created_at_idx", files.c.created_at)
    Index("attachments_run_id_idx", files.c.run_id, postgresql_where=files.c.run_id.is_not(None))
    Index("attachments_inbox_id_idx", files.c.inbox_id, postgresql_where=files.c.inbox_id.is_not(None))
    Index(
        "attachments_chat_message_id_idx",
        files.c.chat_message_id,
        postgresql_where=files.c.chat_message_id.is_not(None),
    )
    links = Table(
        "run_inbox_attachments",
        metadata,
        Column("inbox_id", BigInteger, nullable=False),
        Column("attachment_id", BigInteger, nullable=False),
        fkey("run_inbox_attachments", "inbox_id", "run_inbox.id", ondelete="CASCADE"),
        fkey("run_inbox_attachments", "attachment_id", "attachments.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("inbox_id", "attachment_id", name="run_inbox_attachments_pkey"),
    )
    Index("run_inbox_attachments_attachment_id_idx", links.c.attachment_id)
    return files, links
