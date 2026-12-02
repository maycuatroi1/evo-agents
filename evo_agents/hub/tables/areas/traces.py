"""The tables of the traces of agent systems (0218), which ``evo_agents.hub.tables.core`` adds to its metadata and exposes
as its own attributes (``tables.system_traces``, ``tables.system_spans``, ``tables.agent_ask_briefs``): queries name
them there.

system_traces holds each trace of an agent system (``evo_agents.hub.server.systems``): the system and the
revision of its spec it ran under, the chat and the message of a person that opened it, who wrote that message, and
when it started and last moved, and the plan (plan_id, plan_revision) a system dispatch gave it to run, NULL for a
trace a typed message opened. system_spans holds its spans, named as OpenTelemetry GenAI names them
(``system_context.SPAN_NAMES``): one ``invoke_agent`` span a run (a partial unique index holds it, and maps a run to
its trace), and ``execute_tool`` spans for an ask, a mention, a forward or a query of a knowledge graph. A span names
the agent, the node of the spec it is (``@handle`` for an agent the spec lacks), the node it came from, whether that
edge is off the design and why, its runtime, status and times; content stays where it is (the message, the run) and a
span points at it. Tokens and cost are read from run_spend when a trace is shown. agent_ask_briefs holds the brief an
ask gave the run it made (goal, output, bounds, done_when, refs), which heads that run's prompt.

Revision 0270 gives system_traces the outcome of its work as the entry agent recorded it (``outcome``, met or not_met;
``outcome_left``, what is still to do) and the member of its work chat who marked it handled (``handled_by``,
``handled_at``), all NULL until set (``evo_agents.hub.server.work_cards``).

Revision 0273 gives agent_ask_briefs the outcome of the work an ask, a mention or a reassignment handed its run, as the
agent that took it recorded (``outcome``, the same words; ``outcome_left``), NULL until it records one
(``evo_agents.hub.server.agents.service.asks``); a run handed work with no brief then gets a row with an empty brief.
"""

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

SPAN_NAMES = ("invoke_agent", "execute_tool")  # system_context.SPAN_NAMES; a test keeps the two equal
SPAN_STATUSES = ("running", "ok", "error", "refused")  # system_context.SPAN_STATUSES
OUTCOMES = ("met", "not_met")  # 0270, 0273: work_status.OUTCOMES, what an agent records of the work it took


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(value) for value in values)})"


def trace_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    """(system_traces, system_spans, agent_ask_briefs), added to ``metadata``."""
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
        Column("work_chat_id", BigInteger),  # 0234: the work chat its first hand-off opened (``work_chats``)
        Column("title", Text),  # 0235: what the entry agent set (``work_cards``); NULL: not set
        Column("goal", Text),
        Column("done_when", Text),
        Column("card_message_id", BigInteger),  # 0235: the hub's message in the root thread carrying its card
        Column("card_state", Text),  # 0235: what the card showed when the streams were last told
        Column("plan_id", Text),  # 0237: the plan a system dispatch gave it (``plan_systems``); NULL: none
        Column("plan_revision", Integer),  # 0237: that plan's revision then
        Column("outcome", Text),  # 0270: met or not_met, as the entry agent recorded (``work_cards``); NULL: none
        Column("outcome_left", Text),  # 0270: what it named as still to do; NULL: nothing
        Column("handled_by", BigInteger),  # 0270: the member of the work chat who marked the work handled
        Column("handled_at", DateTime(timezone=True)),  # 0270: when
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
        ForeignKeyConstraint(["handled_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_handled_by_fkey"),  # 0270
        CheckConstraint(_in("outcome", OUTCOMES), name=f"{name}_outcome_check"),  # 0270
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
    )
    Index(f"{name}_system_idx", traces.c.project_id, traces.c.system_slug, traces.c.id.desc())
    Index(f"{name}_chat_idx", traces.c.chat_id, traces.c.id.desc())
    for index, column in (("card_message_idx", traces.c.card_message_id), ("work_chat_idx", traces.c.work_chat_id)):
        Index(f"{name}_{index}", column, postgresql_where=column.is_not(None))  # 0235
    Index(  # 0237: the traces of a plan, which hold its runs while active
        f"{name}_plan_idx", traces.c.project_id, traces.c.plan_id, postgresql_where=traces.c.plan_id.is_not(None)
    )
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
    Index(  # one invoke_agent span a run: the run's place in its trace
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
        Column("outcome", Text),  # 0273: met or not_met, as the agent handed the work recorded (``agent answer``)
        Column("outcome_left", Text),  # 0273: what it named as still to do; NULL: nothing
        stamp("created_at"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name=f"{bname}_run_id_fkey"),
        ForeignKeyConstraint(["asked_by_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{bname}_asked_by_fkey"),
        PrimaryKeyConstraint("run_id", name=f"{bname}_pkey"),
        CheckConstraint("jsonb_typeof(brief) = 'object'", name=f"{bname}_brief_check"),
        CheckConstraint(_in("outcome", OUTCOMES), name=f"{bname}_outcome_check"),  # 0273
    )
    return traces, spans, briefs
