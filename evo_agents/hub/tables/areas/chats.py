"""Tables of chats: members, messages, mentions, reactions, events, bridges and label shares."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Identity,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import fkey, id_column, stamp


def _chats(metadata: MetaData) -> tuple[Table, Table]:
    chats = Table(
        "chats",
        metadata,
        id_column(),
        Column("title", Text, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("event_seq", BigInteger, nullable=False, server_default="0"),
        Column("kind", Text, nullable=False, server_default="group"),
        Column("direct_user_id", BigInteger),
        Column("direct_profile_id", BigInteger),
        Column("image_sha256", Text),
        Column("image_size", BigInteger),
        Column("label_override", JSONB),
        Column("opened_from_message_id", BigInteger),
        fkey("chats", "created_by", "users.id", ondelete="RESTRICT"),
        fkey("chats", "direct_user_id", "users.id", ondelete="RESTRICT"),
        fkey("chats", "direct_profile_id", "agent_profiles.id", ondelete="RESTRICT"),
        fkey("chats", "opened_from_message_id", "chat_messages.id", ondelete="SET NULL", use_alter=True),
        PrimaryKeyConstraint("id", name="chats_pkey"),
        UniqueConstraint("direct_user_id", "direct_profile_id", name="chats_direct_key"),
    )
    Index("chats_image_sha256_idx", chats.c.image_sha256, postgresql_where=chats.c.image_sha256.is_not(None))
    Index(
        "chats_opened_from_key",
        chats.c.opened_from_message_id,
        unique=True,
        postgresql_where=chats.c.opened_from_message_id.is_not(None),
    )
    members = Table(
        "chat_members",
        metadata,
        id_column(),
        Column("chat_id", BigInteger, nullable=False),
        Column("user_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("added_by", BigInteger),
        Column("added_by_run_id", BigInteger),
        stamp("added_at"),
        Column("removed_at", DateTime(timezone=True)),
        Column("last_read_seq", BigInteger, nullable=False, server_default="0"),
        fkey("chat_members", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("chat_members", "user_id", "users.id", ondelete="CASCADE"),
        fkey("chat_members", "profile_id", "agent_profiles.id", ondelete="RESTRICT"),
        fkey("chat_members", "added_by", "users.id", ondelete="RESTRICT"),
        fkey("chat_members", "added_by_run_id", "runs.id", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="chat_members_pkey"),
        UniqueConstraint("chat_id", "user_id", name="chat_members_person_key"),
        UniqueConstraint("chat_id", "profile_id", name="chat_members_agent_key"),
    )
    Index("chat_members_user_idx", members.c.user_id, postgresql_where=members.c.removed_at.is_(None))
    return chats, members


def _messages(metadata: MetaData) -> tuple[Table, Table]:
    messages = Table(
        "chat_messages",
        metadata,
        id_column(),
        Column("chat_id", BigInteger, nullable=False),
        Column("seq", BigInteger, nullable=False),
        Column("thread_root_id", BigInteger),
        Column("author_user_id", BigInteger),
        Column("author_profile_id", BigInteger),
        Column("run_id", BigInteger),
        Column("body", Text, nullable=False),
        Column("label", JSONB, nullable=False),
        stamp("created_at"),
        Column("via", Text),
        Column("from_output_id", BigInteger),
        Column("copied_from_id", BigInteger),
        Column("guest_name", Text),
        Column("repeats_id", BigInteger),
        Column("turn_run_id", BigInteger),
        fkey("chat_messages", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("chat_messages", "thread_root_id", "chat_messages.id", ondelete="CASCADE"),
        fkey("chat_messages", "author_user_id", "users.id", ondelete="RESTRICT"),
        fkey("chat_messages", "author_profile_id", "agent_profiles.id", ondelete="RESTRICT"),
        fkey("chat_messages", "run_id", "runs.id", ondelete="SET NULL"),
        fkey("chat_messages", "from_output_id", "run_outputs.id", ondelete="SET NULL", use_alter=True),
        fkey("chat_messages", "copied_from_id", "chat_messages.id", ondelete="SET NULL"),
        fkey("chat_messages", "repeats_id", "chat_messages.id", ondelete="SET NULL"),
        fkey("chat_messages", "turn_run_id", "runs.id", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="chat_messages_pkey"),
        UniqueConstraint("chat_id", "seq", name="chat_messages_seq_key"),
    )
    Index(
        "chat_messages_thread_idx",
        messages.c.thread_root_id,
        messages.c.id,
        postgresql_where=messages.c.thread_root_id.is_not(None),
    )
    Index(
        "chat_messages_run_idx",
        messages.c.run_id,
        messages.c.id,
        postgresql_where=messages.c.run_id.is_not(None),
    )
    Index(
        "chat_messages_from_answer_idx",
        messages.c.author_user_id,
        messages.c.created_at,
        postgresql_where=messages.c.from_output_id.is_not(None),
    )
    mentions = Table(
        "chat_mentions",
        metadata,
        Column("message_id", BigInteger, nullable=False),
        Column("ordinal", SmallInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("via", Text),
        Column("user_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("run_id", BigInteger),
        Column("refusal", Text),
        fkey("chat_mentions", "message_id", "chat_messages.id", ondelete="CASCADE"),
        fkey("chat_mentions", "user_id", "users.id", ondelete="CASCADE"),
        fkey("chat_mentions", "profile_id", "agent_profiles.id", ondelete="RESTRICT"),
        fkey("chat_mentions", "run_id", "runs.id", ondelete="SET NULL"),
        PrimaryKeyConstraint("message_id", "ordinal", name="chat_mentions_pkey"),
    )
    return messages, mentions


def _reactions(metadata: MetaData) -> tuple[Table, Table]:
    reactions = Table(
        "chat_reactions",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("message_id", BigInteger, nullable=False),
        Column("user_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("emoji", Text, nullable=False),
        stamp("created_at"),
        fkey("chat_reactions", "message_id", "chat_messages.id", ondelete="CASCADE"),
        fkey("chat_reactions", "user_id", "users.id", ondelete="CASCADE"),
        fkey("chat_reactions", "profile_id", "agent_profiles.id", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="chat_reactions_pkey"),
        UniqueConstraint("message_id", "user_id", "emoji", name="chat_reactions_person_key"),
        UniqueConstraint("message_id", "profile_id", "emoji", name="chat_reactions_agent_key"),
    )
    events = Table(
        "chat_events",
        metadata,
        Column("chat_id", BigInteger, nullable=False),
        Column("seq", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("body", JSONB, nullable=False),
        stamp("created_at"),
        fkey("chat_events", "chat_id", "chats.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("chat_id", "seq", name="chat_events_pkey"),
    )
    return reactions, events


def _chat_runs(runs: Table) -> None:
    runs.append_column(Column("chat_id", BigInteger))
    runs.append_column(Column("chat_message_id", BigInteger))
    runs.append_column(Column("hop", SmallInteger))
    runs.append_column(Column("seen_audience", ARRAY(Text), nullable=False, server_default="{}"))
    runs.append_constraint(fkey("runs", "chat_id", "chats.id", ondelete="RESTRICT"))
    # chat_messages.run_id points back at runs: this key is made apart from the tables, so that they sort
    runs.append_constraint(fkey("runs", "chat_message_id", "chat_messages.id", ondelete="RESTRICT", use_alter=True))
    Index("runs_chat_idx", runs.c.chat_id, runs.c.queued_at, postgresql_where=runs.c.chat_id.is_not(None))


def chat_tables(metadata: MetaData, runs: Table) -> tuple[Table, Table, Table, Table, Table, Table]:
    found = (*_chats(metadata), *_messages(metadata), *_reactions(metadata))
    _chat_runs(runs)
    return found


def share_table(metadata: MetaData) -> Table:
    return Table(
        "chat_label_shares",
        metadata,
        Column("chat_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("user_id", BigInteger, nullable=False),
        Column("shared_by", BigInteger, nullable=False),
        stamp("shared_at"),
        fkey("chat_label_shares", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("chat_label_shares", "project_id", "projects.id", ondelete="CASCADE"),
        fkey("chat_label_shares", "user_id", "users.id", ondelete="CASCADE"),
        fkey("chat_label_shares", "shared_by", "users.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("chat_id", "project_id", "user_id", name="chat_label_shares_pkey"),
    )


def bridge_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    bridges = Table(
        "chat_bridges",
        metadata,
        id_column(),
        Column("chat_id", BigInteger, nullable=False),
        Column("plugin", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("external_id", Text, nullable=False),
        Column("config", JSONB, nullable=False, server_default="{}"),
        Column("state", JSONB, nullable=False, server_default="{}"),
        Column("linked_by", BigInteger),
        stamp("linked_at"),
        Column("unlinked_at", DateTime(timezone=True)),
        Column("unlinked_by", BigInteger),
        Column("unlinked_via", Text),
        Column("paused_at", DateTime(timezone=True)),
        Column("paused_by", BigInteger),
        fkey("chat_bridges", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("chat_bridges", "linked_by", "users.id", ondelete="SET NULL"),
        fkey("chat_bridges", "unlinked_by", "users.id", ondelete="SET NULL"),
        fkey("chat_bridges", "paused_by", "users.id", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="chat_bridges_pkey"),
    )
    linked = bridges.c.unlinked_at.is_(None)
    Index("chat_bridges_external_key", bridges.c.kind, bridges.c.external_id, unique=True, postgresql_where=linked)
    Index("chat_bridges_chat_idx", bridges.c.chat_id, postgresql_where=linked)
    codes = Table(
        "chat_bridge_codes",
        metadata,
        id_column(),
        Column("chat_id", BigInteger, nullable=False),
        Column("user_id", BigInteger, nullable=False),
        Column("token_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("code_hash", Text, nullable=False),
        stamp("created_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        Column("used_at", DateTime(timezone=True)),
        fkey("chat_bridge_codes", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("chat_bridge_codes", "user_id", "users.id", ondelete="CASCADE"),
        fkey("chat_bridge_codes", "token_id", "tokens.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="chat_bridge_codes_pkey"),
        UniqueConstraint("code_hash", name="chat_bridge_codes_code_hash_key"),
    )
    Index("chat_bridge_codes_user_idx", codes.c.user_id)
    carried = Table(
        "chat_bridge_messages",
        metadata,
        Column("bridge_id", BigInteger, nullable=False),
        Column("message_id", BigInteger, nullable=False),
        Column("direction", Text, nullable=False),
        Column("external_id", Text, nullable=False),
        stamp("created_at"),
        fkey("chat_bridge_messages", "bridge_id", "chat_bridges.id", ondelete="CASCADE"),
        fkey("chat_bridge_messages", "message_id", "chat_messages.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("bridge_id", "message_id", "direction", name="chat_bridge_messages_pkey"),
        UniqueConstraint("bridge_id", "external_id", name="chat_bridge_messages_external_key"),
    )
    Index("chat_bridge_messages_message_idx", carried.c.message_id)
    return bridges, codes, carried
