"""The tables of workers (0009), which ``evo_agents.hub.tables.core`` adds to its metadata and exposes as its own attributes
(``tables.workers``, ``tables.worker_projects``, ``tables.worker_pairings``): queries name them there.

workers holds each machine a member registered to run plan steps for them: its owner, its token, its name (unique
among the owner's workers not revoked), what its host and daemon reported, its settings (slots, labels, plugins,
dispatch_from, version_locked) and when it was drained or revoked (``evo_agents.hub.server.workers.routes.workers``). The columns of
0048 keep the daemon's own updating: version_locked, its owner's lock on the version its daemon runs (false by
default); agent_commit, the commit of evo-agents its last heartbeat said it runs; self_update, what that heartbeat said
of updating itself to the tag nightly; self_update_since, when the hub first got the state self_update holds, in an
unbroken line of heartbeats that said it. kg_sync (0053) is what its last heartbeat said of keeping fresh the graphs of
the projects whose night shift it is on duty for (``evo_agents.worker.kg_sync``). The columns of 0065 keep its owner's
Update now: update_requested_at, when the last one was asked for; update_ended_at, when it ended (NULL while it is
open, or when none was asked for), update_outcome how (``runs.UPDATE_NOW_OUTCOMES``) and update_reason why, when the
daemon said. The columns of 0108 keep the newest report of its daemon's doctor (``evo_agents.hub.server.workers.service.doctor``):
doctor_at, when the hub took it; doctor_high and doctor_medium, its findings of each severity; doctor_findings, the
findings (code, severity, detail). hub_nightly (0065) is one row, the commit the tag nightly pointed to when the hub last read it and when
that was (``evo_agents.hub.nightly``), absent until the hub first read it; 0286 adds the package version at that commit,
since when the hub runs behind it and when its hub admins were told (``evo_agents.hub.server.health``). browser (0119) is what its last heartbeat
said of the Chromium its daemon starts for a run (``evo_agents.worker.browser``), NULL when it said nothing of one.
The columns of 0146 keep its owner's Install browser as those of 0065 keep Update now: browser_install_requested_at,
browser_install_ended_at, browser_install_outcome (``runs.BROWSER_INSTALL_OUTCOMES``) and browser_install_reason
(``evo_agents.hub.server.browser.service.install``).
machine (0278) is the key of its machine its daemon last sent, which groups the workers of one machine; NULL from a
daemon that sends none, grouped by hostname (``evo_agents.hub.machines``). machine_samples holds one row a machine a
minute and owner of what their heartbeats said (``evo_agents.hub.machine_samples``). machine_stops (0279) holds one row
a machine and owner while the machine takes no run, the stop its owner got the notice machine_stopped of
(``evo_agents.hub.server.workers.service.machine_notices``). remote_outages (0281) holds one row an outage of a Git
remote, by its host and kind (``REMOTE_OUTAGE_KINDS``), open while ended_at is NULL, one open outage a host at most.
project_networks (0290) holds the networks of a project its admin declared: a name unique in the project, its host:port
targets and whether every run of the project needs it; workers.networks (0290) is what the hub took of the probes of
them its last heartbeat reported (``evo_agents.hub.server.workers.repository.networks``).
worker_projects lists the projects a worker takes runs of; worker_pairings holds the pairing codes a member creates
for a machine to join with.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    column,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import id_column, stamp, when

REMOTE_OUTAGE_KINDS = ("tls", "dns", "route", "timeout", "refused", "other")  # what failed in an outage of a remote


def workers_table(metadata: MetaData) -> Table:
    """workers, added to ``metadata`` with its index of names."""
    workers = Table(
        "workers",
        metadata,
        id_column(),
        Column("owner_id", BigInteger, nullable=False),
        Column("token_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("hostname", Text, nullable=False),
        Column("os", Text, nullable=False),
        Column("arch", Text, nullable=False),
        Column("agent_version", Text, nullable=False),
        Column("slots", SmallInteger, nullable=False, server_default="1"),
        Column("labels", ARRAY(Text), nullable=False, server_default="{}"),
        Column("runtimes", JSONB, nullable=False, server_default="{}"),
        Column("checkouts", JSONB, nullable=False, server_default="{}"),
        Column("free_slots", SmallInteger),
        Column("allow_web_terminal", Boolean, nullable=False, server_default=false()),
        stamp("created_at"),
        when("last_heartbeat_at"),
        when("drained_at"),
        when("revoked_at"),
        Column("dispatch_from", Text, nullable=False, server_default="any"),
        Column("run_kinds", ARRAY(Text)),
        Column("features", ARRAY(Text)),  # what its daemon says it does besides its kinds of run (0025)
        when("steady_since"),  # the first heartbeat of the worker's current run of them, none late (0023)
        Column("version_locked", Boolean, nullable=False, server_default=false()),  # 0048
        Column("agent_commit", Text),  # 0048
        Column("self_update", JSONB),  # 0048
        when("self_update_since"),  # 0048
        Column("kg_sync", JSONB),  # 0053
        Column("shared", Boolean, nullable=False, server_default=false()),  # 0062
        when("update_requested_at"),  # 0065
        when("update_ended_at"),  # 0065
        Column("update_outcome", Text),  # 0065
        Column("update_reason", Text),  # 0065
        Column("browser", JSONB),  # 0119
        when("browser_install_requested_at"),  # 0146
        when("browser_install_ended_at"),  # 0146
        Column("browser_install_outcome", Text),  # 0146
        Column("browser_install_reason", Text),  # 0146
        when("doctor_at"),  # 0108
        Column("doctor_high", SmallInteger),  # 0108
        Column("doctor_medium", SmallInteger),  # 0108
        Column("doctor_findings", JSONB),  # 0108
        Column("health", JSONB),  # 0239: its free disk and runtimes' logins, as its last heartbeat said; NULL: none
        Column("machine", Text),  # 0278: the key of its machine its daemon last sent (machines.KEY_PATTERN); NULL: none
        # 0290: what the hub took of its last heartbeat's probes of networks, one object a network; []: none
        Column("networks", JSONB, nullable=False, server_default="[]"),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="workers_owner_id_fkey"),
        ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT", name="workers_token_id_fkey"),
        PrimaryKeyConstraint("id", name="workers_pkey"),
        UniqueConstraint("token_id", name="workers_token_id_key"),
    )
    Index(
        "workers_name_key",
        workers.c.owner_id,
        func.lower(workers.c.name),
        unique=True,
        postgresql_where=workers.c.revoked_at.is_(None),
    )
    return workers


def nightly_table(metadata: MetaData) -> Table:
    """hub_nightly, added to ``metadata``: at most one row, id 1."""
    return Table(
        "hub_nightly",
        metadata,
        Column("id", SmallInteger, nullable=False, server_default="1"),
        Column("commit_sha", Text, nullable=False),
        Column("read_at", DateTime(timezone=True), nullable=False),
        Column("version", Text),
        Column("behind_since", DateTime(timezone=True)),
        Column("behind_told_at", DateTime(timezone=True)),
        PrimaryKeyConstraint("id", name="hub_nightly_pkey"),
    )


def machine_samples_table(metadata: MetaData) -> Table:
    """machine_samples (0278), added to ``metadata``: one row a machine, owner and minute (``evo_agents.hub.machine_samples``)."""
    samples = Table(
        "machine_samples",
        metadata,
        Column("machine", Text, nullable=False),  # machines.key: its daemon's machine, else its hostname
        Column("owner_id", BigInteger, nullable=False),  # the owner of the workers that sent its heartbeats
        Column("minute", DateTime(timezone=True), nullable=False),
        Column("heartbeats", Integer, nullable=False, server_default="0"),
        Column("worker_ids", ARRAY(BigInteger), nullable=False, server_default="{}"),
        Column("cpu_pct", Float),
        Column("load1", Float),
        Column("pressure_pct", Float),
        Column("memory_used_pct", Float),
        Column("stall_pct", Float),
        Column("disk_free_gb", Float),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="machine_samples_owner_id_fkey"),
        PrimaryKeyConstraint("machine", "owner_id", "minute", name="machine_samples_pkey"),
    )
    Index("machine_samples_minute_idx", samples.c.minute)
    return samples


def worker_tables(metadata: MetaData) -> tuple[Table, Table, Table, Table]:
    """workers, worker_projects, worker_pairings and hub_nightly, added to ``metadata``."""
    workers = workers_table(metadata)
    worker_projects = Table(
        "worker_projects",
        metadata,
        Column("worker_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="worker_projects_project_id_fkey"
        ),
        ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="CASCADE", name="worker_projects_worker_id_fkey"),
        PrimaryKeyConstraint("worker_id", "project_id", name="worker_projects_pkey"),
    )
    worker_pairings = Table(
        "worker_pairings",
        metadata,
        id_column(),
        Column("code_selector", Text, nullable=False),
        Column("code_hash", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("projects", ARRAY(BigInteger), nullable=False),
        Column("slots", SmallInteger, nullable=False, server_default="1"),
        Column("labels", ARRAY(Text), nullable=False, server_default="{}"),
        Column("allow_web_terminal", Boolean, nullable=False, server_default=false()),
        Column("attempts", SmallInteger, nullable=False, server_default="0"),
        stamp("created_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        when("used_at"),
        Column("worker_id", BigInteger),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="worker_pairings_owner_id_fkey"),
        ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="CASCADE", name="worker_pairings_worker_id_fkey"),
        PrimaryKeyConstraint("id", name="worker_pairings_pkey"),
        UniqueConstraint("worker_id", name="worker_pairings_worker_id_key"),
    )
    Index(
        "worker_pairings_selector_key",
        worker_pairings.c.code_selector,
        unique=True,
        postgresql_where=worker_pairings.c.used_at.is_(None),
    )
    Index("worker_pairings_owner_idx", worker_pairings.c.owner_id, postgresql_where=worker_pairings.c.used_at.is_(None))
    return workers, worker_projects, worker_pairings, nightly_table(metadata)


def machine_stops_table(metadata: MetaData) -> Table:
    """machine_stops (0279), added to ``metadata``: one row a machine and owner while a stop of it goes on
    (``evo_agents.hub.server.workers.service.machine_notices``)."""
    return Table(
        "machine_stops",
        metadata,
        Column("machine", Text, nullable=False),  # machines.key
        Column("owner_id", BigInteger, nullable=False),
        Column("state", Text, nullable=False),  # the state of machines.STOPPED the stop opened in
        Column("opened_at", DateTime(timezone=True), nullable=False),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="machine_stops_owner_id_fkey"),
        PrimaryKeyConstraint("machine", "owner_id", name="machine_stops_pkey"),
    )


def remote_outages_table(metadata: MetaData) -> Table:
    """remote_outages (0281), added to ``metadata`` with its indexes: one row an outage of a Git remote, open while
    ended_at is NULL, and one open outage a host at most (``remote_outages_open_key``)."""
    outages = Table(
        "remote_outages",
        metadata,
        id_column(),
        Column("host", Text, nullable=False),  # the host of the remote, such as git.northwind.test
        Column("kind", Text, nullable=False),  # one of REMOTE_OUTAGE_KINDS
        Column("error", Text, nullable=False),  # the line of the failure, its secrets masked, at most 500 characters
        stamp("since"),
        when("last_probe_at"),
        Column("probe_error", Text),  # what the last probe said, NULL before one or after one that passed
        when("notified_at"),
        when("ended_at"),
        PrimaryKeyConstraint("id", name="remote_outages_pkey"),
        CheckConstraint(column("kind").in_(REMOTE_OUTAGE_KINDS), name="remote_outages_kind_check"),
    )
    Index("remote_outages_open_key", outages.c.host, unique=True, postgresql_where=outages.c.ended_at.is_(None))
    Index("remote_outages_ended_at_idx", outages.c.ended_at)
    return outages


NETWORK_NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,39}$"  # evo_agents.hub.runs.core.NETWORK_NAME


def project_networks_table(metadata: MetaData) -> Table:
    """project_networks (0290), added to ``metadata``: the networks of a project, each a name unique in the project,
    its targets (a JSON array of host:port strings), whether every run of the project needs it (``is_default``), who
    set it last and when, and when the admins were told no ready node reached it (``unreached_notified_at``)."""
    name = "project_networks"
    return Table(
        name,
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("targets", JSONB, nullable=False, server_default="[]"),
        Column("is_default", Boolean, nullable=False, server_default=false()),
        Column("updated_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        Column(
            "unreached_notified_at", DateTime(timezone=True)
        ),  # the notice network_unreached of an outage; NULL: none
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "name", name=f"{name}_project_id_name_key"),
        CheckConstraint(column("name").regexp_match(NETWORK_NAME_PATTERN), name=f"{name}_name_check"),
        CheckConstraint("jsonb_typeof(targets) = 'array'", name=f"{name}_targets_check"),
    )
