"""Table of the threads the hub opens to an agent system's Orchestrator."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

RULES = ("failed", "stale", "escalate", "loop", "idle", "rounds", "budget", "ops", "draft")
OUTCOMES = ("answer", "reassign", "ask_owner")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(value) for value in values)})"


def orchestrator_tables(metadata: MetaData) -> Table:
    name = "orchestrator_threads"
    threads = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("system_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("trace_id", BigInteger),
        Column("subject", Text, nullable=False),
        Column("subject_run_id", BigInteger),
        Column("rule", Text, nullable=False),
        Column("key", Text),
        Column("evidence", JSONB, nullable=False, server_default="[]"),
        Column("chat_id", BigInteger),
        Column("root_message_id", BigInteger),
        Column("orchestrator_run_id", BigInteger),
        Column("asker_run_id", BigInteger),
        Column("wait_id", BigInteger),
        Column("hop", Integer, nullable=False, server_default="1"),
        Column("outcome", Text),
        Column("closed_at", DateTime(timezone=True)),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(["system_id"], ["agent_systems.id"], ondelete="CASCADE", name=f"{name}_system_id_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["trace_id"], ["system_traces.id"], ondelete="SET NULL", name=f"{name}_trace_id_fkey"),
        ForeignKeyConstraint(["subject_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_subject_run_id_fkey"),
        ForeignKeyConstraint(["chat_id"], ["chats.id"], ondelete="SET NULL", name=f"{name}_chat_id_fkey"),
        ForeignKeyConstraint(
            ["root_message_id"], ["chat_messages.id"], ondelete="SET NULL", name=f"{name}_root_message_id_fkey"
        ),
        ForeignKeyConstraint(
            ["orchestrator_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_orchestrator_run_id_fkey"
        ),
        ForeignKeyConstraint(["asker_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_asker_run_id_fkey"),
        ForeignKeyConstraint(["wait_id"], ["decisions.id"], ondelete="SET NULL", name=f"{name}_wait_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        CheckConstraint(_in("rule", RULES), name=f"{name}_rule_check"),
        CheckConstraint(f"outcome is null or {_in('outcome', OUTCOMES)}", name=f"{name}_outcome_check"),
        CheckConstraint("jsonb_typeof(evidence) = 'array'", name=f"{name}_evidence_check"),
    )
    Index(f"{name}_key", threads.c.key, unique=True, postgresql_where=threads.c.key.is_not(None))
    Index(f"{name}_thread_idx", threads.c.chat_id, threads.c.root_message_id)
    Index(f"{name}_system_idx", threads.c.system_id, threads.c.id.desc())
    return threads
