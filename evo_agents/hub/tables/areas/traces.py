"""Tables of agent-system traces, their spans and ask briefs."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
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
    false,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import stamp

SPAN_NAMES = ("invoke_agent", "execute_tool")
SPAN_STATUSES = ("running", "ok", "error", "refused")
OUTCOMES = ("met", "not_met")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(value) for value in values)})"


def trace_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    name = "system_traces"
    traces = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("system_id", BigInteger),
        Column("system_slug", Text, nullable=False),
        Column("system_revision", Integer, nullable=False),
        Column("chat_id", BigInteger),
        Column("message_id", BigInteger),
        Column("opened_by", BigInteger),
        Column("work_chat_id", BigInteger),
        Column("title", Text),
        Column("goal", Text),
        Column("done_when", Text),
        Column("card_message_id", BigInteger),
        Column("card_state", Text),
        Column("plan_id", Text),
        Column("plan_revision", Integer),
        Column("outcome", Text),
        Column("outcome_left", Text),
        Column("handled_by", BigInteger),
        Column("handled_at", DateTime(timezone=True)),
        stamp("started_at"),
        stamp("last_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["system_id"], ["agent_systems.id"], ondelete="SET NULL", name=f"{name}_system_id_fkey"),
        ForeignKeyConstraint(["chat_id"], ["chats.id"], ondelete="SET NULL", name=f"{name}_chat_id_fkey"),
        ForeignKeyConstraint(["message_id"], ["chat_messages.id"], ondelete="SET NULL", name=f"{name}_message_id_fkey"),
        ForeignKeyConstraint(["opened_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_opened_by_fkey"),
        ForeignKeyConstraint(["work_chat_id"], ["chats.id"], ondelete="SET NULL", name=f"{name}_work_chat_id_fkey"),
        ForeignKeyConstraint(
            ["card_message_id"], ["chat_messages.id"], ondelete="SET NULL", name=f"{name}_card_message_id_fkey"
        ),
        ForeignKeyConstraint(["handled_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_handled_by_fkey"),
        CheckConstraint(_in("outcome", OUTCOMES), name=f"{name}_outcome_check"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
    )
    Index(f"{name}_system_idx", traces.c.project_id, traces.c.system_slug, traces.c.id.desc())
    Index(f"{name}_chat_idx", traces.c.chat_id, traces.c.id.desc())
    for index, column in (("card_message_idx", traces.c.card_message_id), ("work_chat_idx", traces.c.work_chat_id)):
        Index(f"{name}_{index}", column, postgresql_where=column.is_not(None))
    Index(f"{name}_plan_idx", traces.c.project_id, traces.c.plan_id, postgresql_where=traces.c.plan_id.is_not(None))
    sname = "system_spans"
    spans = Table(
        sname,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("trace_id", BigInteger, nullable=False),
        Column("parent_id", BigInteger),
        Column("run_id", BigInteger),
        Column("project_id", BigInteger),
        Column("name", Text, nullable=False),
        Column("tool", Text),
        Column("agent", Text, nullable=False),
        Column("node", Text),
        Column("from_node", Text),
        Column("to_node", Text),
        Column("runtime", Text),
        Column("status", Text, nullable=False, server_default="ok"),
        Column("off_design", Boolean, nullable=False, server_default=false()),
        Column("reason", Text),
        Column("message_id", BigInteger),
        Column("attributes", JSONB, nullable=False, server_default="{}"),
        stamp("started_at"),
        Column("ended_at", DateTime(timezone=True)),
        ForeignKeyConstraint(["trace_id"], ["system_traces.id"], ondelete="CASCADE", name=f"{sname}_trace_id_fkey"),
        ForeignKeyConstraint(["parent_id"], ["system_spans.id"], ondelete="SET NULL", name=f"{sname}_parent_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name=f"{sname}_run_id_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL", name=f"{sname}_project_id_fkey"),
        ForeignKeyConstraint(
            ["message_id"], ["chat_messages.id"], ondelete="SET NULL", name=f"{sname}_message_id_fkey"
        ),
        PrimaryKeyConstraint("id", name=f"{sname}_pkey"),
        CheckConstraint(_in("name", SPAN_NAMES), name=f"{sname}_name_check"),
        CheckConstraint(_in("status", SPAN_STATUSES), name=f"{sname}_status_check"),
        CheckConstraint("jsonb_typeof(attributes) = 'object'", name=f"{sname}_attributes_check"),
    )
    Index(f"{sname}_trace_idx", spans.c.trace_id, spans.c.id)
    Index(
        f"{sname}_run_key",
        spans.c.run_id,
        unique=True,
        postgresql_where=(spans.c.name == "invoke_agent") & spans.c.run_id.is_not(None),
    )
    bname = "agent_ask_briefs"
    briefs = Table(
        bname,
        metadata,
        Column("run_id", BigInteger, nullable=False),
        Column("asked_by_run_id", BigInteger),
        Column("brief", JSONB, nullable=False),
        Column("outcome", Text),
        Column("outcome_left", Text),
        stamp("created_at"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name=f"{bname}_run_id_fkey"),
        ForeignKeyConstraint(["asked_by_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{bname}_asked_by_fkey"),
        PrimaryKeyConstraint("run_id", name=f"{bname}_pkey"),
        CheckConstraint("jsonb_typeof(brief) = 'object'", name=f"{bname}_brief_check"),
        CheckConstraint(_in("outcome", OUTCOMES), name=f"{bname}_outcome_check"),
    )
    return traces, spans, briefs
