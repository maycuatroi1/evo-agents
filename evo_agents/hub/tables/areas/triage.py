"""Tables of the triage threads of failed runs and of Curator proposals."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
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
    func,
    true,
)

from evo_agents.hub.tables.columns import fkey


def triage_tables(metadata: MetaData, projects: Table, runs: Table) -> tuple[Table, Table]:
    del runs  # its keys are named by table and column, like the other tables' of this package
    projects.append_column(Column("triage_enabled", Boolean, nullable=False, server_default=true()))
    chats = Table(
        "triage_chats",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("plan_id", Text),
        Column("chat_id", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey("triage_chats", "project_id", "projects.id", ondelete="CASCADE"),
        fkey("triage_chats", "chat_id", "chats.id", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="triage_chats_pkey"),
        UniqueConstraint("chat_id", name="triage_chats_chat_id_key"),
        UniqueConstraint("project_id", "plan_id", name="triage_chats_plan_key", postgresql_nulls_not_distinct=True),
    )
    triage = Table(
        "run_triage",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("run_id", BigInteger, nullable=False),
        Column("chat_id", BigInteger, nullable=False),
        Column("root_message_id", BigInteger, nullable=False),
        Column("cause", Text),
        Column("cause_inferred", Boolean, nullable=False, server_default="false"),
        Column("agent_run_id", BigInteger),
        Column("chain_depth", SmallInteger, nullable=False, server_default="0"),
        Column("auto_reruns", SmallInteger, nullable=False, server_default="0"),
        Column("opened_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey("run_triage", "run_id", "runs.id", ondelete="CASCADE"),
        fkey("run_triage", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("run_triage", "root_message_id", "chat_messages.id", ondelete="CASCADE"),
        fkey("run_triage", "agent_run_id", "runs.id", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="run_triage_pkey"),
        UniqueConstraint("run_id", name="run_triage_run_id_key"),
    )
    Index("run_triage_chat_idx", triage.c.chat_id)
    return chats, triage


def proposal_thread_table(metadata: MetaData) -> Table:
    return Table(
        "proposal_threads",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("proposal_id", BigInteger, nullable=False),
        Column("chat_id", BigInteger, nullable=False),
        Column("root_message_id", BigInteger, nullable=False),
        Column("agent_run_id", BigInteger),
        Column("opened_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("asked_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey("proposal_threads", "proposal_id", "proposals.id", ondelete="CASCADE"),
        fkey("proposal_threads", "chat_id", "chats.id", ondelete="CASCADE"),
        fkey("proposal_threads", "root_message_id", "chat_messages.id", ondelete="CASCADE"),
        fkey("proposal_threads", "agent_run_id", "runs.id", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="proposal_threads_pkey"),
        UniqueConstraint("proposal_id", name="proposal_threads_proposal_id_key"),
        UniqueConstraint("chat_id", "root_message_id", name="proposal_threads_root_key"),
    )
