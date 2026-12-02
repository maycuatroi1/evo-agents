"""The tables of a project's cron jobs (0243, plan hub-cron-jobs), which ``evo_agents.hub.tables.core`` adds to its metadata
and exposes as its own attributes (``tables.cron_jobs``, ``tables.cron_fires``, ``tables.cron_offers``): queries name
them there.
``evo_agents.hub.server.cron.repository.store`` reads and writes them; ``docs/hub.md``, section Cron jobs, describes the model.

- cron_jobs: each cron job of a project: its name (unique in the project), five cron fields and IANA time zone, the
  kind of work it starts (``agent``: an agent profile, the chat its threads go in, NULL for the owner's direct chat
  with the agent, and a prompt; ``plan``: a plan of the project; ``command``: a shell command line, the repo it runs
  in, NULL for an empty directory, and its time limit in minutes), its owner (who made it; runs are dispatched as
  them), its revision, who changed it last and when, its pause: when, by whom (NULL: the hub paused it) and why, and
  when it was resumed last (0245; NULL: never), from which it fires and its breaker counts.
- cron_fires: each fire of a job, one per (job, scheduled minute) (``cron_fires_job_id_scheduled_for_key``): when it
  was due, whether someone pressed "run now" (``manual``, its ``actor_id``), its outcome (``started``, ``busy``,
  ``missed``, ``refused`` or, from 0274, ``quiet``: its run ended with NO_REPLY and posted nothing; NULL while the hub
  has not handled it yet), why, and the run it started.
- cron_offers (0274): each cron job an agent of a chat thread made or offered, and the card the thread shows for it:
  the thread, the card message, the run and agent, the name, schedule, time zone and prompt as shown (never changed
  after), its state (``open``, ``created`` with its job, ``dismissed`` or ``expired``), who decided and when, and
  when an open offer expires. A thread holds one open offer at most (``cron_offers_open_key``).

runs gain ``cron_job_id``, the job whose fire queued the run (NULL for any other run; ``runs_cron_job_idx``), which
counts a job busy and sums the cost of its runs; ``cron_columns`` adds it to the runs table it is given.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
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
    UniqueConstraint,
    false,
)

from evo_agents.hub.tables.columns import fkey, stamp, when

KINDS = ("agent", "plan", "command")
OUTCOMES = ("started", "busy", "missed", "refused", "quiet")
OFFER_STATES = ("open", "created", "dismissed", "expired")
NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"


def _jobs(metadata: MetaData) -> Table:
    name = "cron_jobs"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("cron", Text, nullable=False),
        Column("timezone", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("profile_id", BigInteger),
        Column("chat_id", BigInteger),
        Column("prompt", Text),
        Column("plan_id", Text),
        Column("command", Text),
        Column("repo", Text),
        Column("timeout_minutes", Integer),
        Column("owner_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False, server_default="1"),
        Column("updated_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        when("paused_at"),
        Column("paused_by", BigInteger),
        Column("paused_reason", Text),
        when("resumed_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "profile_id", "agent_profiles", ondelete="SET NULL"),
        fkey(name, "chat_id", "chats", ondelete="SET NULL"),
        fkey(name, "owner_id", "users", ondelete="CASCADE"),
        fkey(name, "updated_by", "users", ondelete="SET NULL"),
        fkey(name, "paused_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "name", name=f"{name}_project_id_name_key"),
    )


def _fires(metadata: MetaData) -> Table:
    name = "cron_fires"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("job_id", BigInteger, nullable=False),
        Column("scheduled_for", DateTime(timezone=True), nullable=False),
        Column("manual", Boolean, nullable=False, server_default=false()),
        Column("actor_id", BigInteger),
        Column("outcome", Text),
        Column("reason", Text),
        Column("run_id", BigInteger),
        stamp("created_at"),
        when("handled_at"),
        fkey(name, "job_id", "cron_jobs", ondelete="CASCADE"),
        fkey(name, "actor_id", "users", ondelete="SET NULL"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("job_id", "scheduled_for", name=f"{name}_job_id_scheduled_for_key"),
    )
    Index(f"{name}_pending_idx", table.c.id, postgresql_where=table.c.outcome.is_(None))
    return table


def _offers(metadata: MetaData) -> Table:
    name = "cron_offers"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("chat_id", BigInteger, nullable=False),
        Column("root_id", BigInteger, nullable=False),
        Column("message_id", BigInteger),
        Column("run_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("name", Text, nullable=False),
        Column("cron", Text, nullable=False),
        Column("timezone", Text, nullable=False),
        Column("prompt", Text, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        Column("job_id", BigInteger),
        Column("decided_by", BigInteger),
        when("decided_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        stamp("created_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "chat_id", "chats", ondelete="CASCADE"),
        fkey(name, "root_id", "chat_messages", ondelete="CASCADE"),
        fkey(name, "message_id", "chat_messages", ondelete="SET NULL"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "profile_id", "agent_profiles", ondelete="SET NULL"),
        fkey(name, "job_id", "cron_jobs", ondelete="SET NULL"),
        fkey(name, "decided_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
    )
    Index(f"{name}_open_key", table.c.chat_id, table.c.root_id, unique=True, postgresql_where=table.c.state == "open")
    Index(f"{name}_message_idx", table.c.message_id)
    return table


def cron_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    """(cron_jobs, cron_fires, cron_offers), added to ``metadata``."""
    return _jobs(metadata), _fires(metadata), _offers(metadata)


def cron_columns(runs: Table) -> None:
    """Give ``runs`` the job whose fire queued it (0243)."""
    runs.append_column(Column("cron_job_id", BigInteger))
    runs.append_constraint(
        ForeignKeyConstraint(["cron_job_id"], ["cron_jobs.id"], ondelete="SET NULL", name="runs_cron_job_id_fkey")
    )
    Index("runs_cron_job_idx", runs.c.cron_job_id, runs.c.id.desc(), postgresql_where=runs.c.cron_job_id.is_not(None))
