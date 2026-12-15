"""Postgres for the hub tests."""

import functools
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import quote

import pytest

DSN = os.environ.get("EVO_HUB_TEST_DSN", "").strip()
SKIP_REASON = "EVO_HUB_TEST_DSN is not set: hub tests need Postgres"
REQUIRE_ENV = "EVO_HUB_TEST_REQUIRE_DSN"
if os.environ.get(REQUIRE_ENV, "").strip() and not DSN:
    raise pytest.UsageError(f"{REQUIRE_ENV} is set but EVO_HUB_TEST_DSN is not: hub tests need Postgres")
READY_TIMEOUT = 30.0
SERVER_STACK = (
    "fastapi",
    "uvicorn",
    "psycopg",
    "psycopg_pool",
    "alembic",
    "sqlalchemy",
    "httpx",
    "boto3",
    "procrastinate",
    "moto",
    "cryptography",
)
BLOB_TABLES = frozenset({"blobs", "blob_uploads"})
QUEUE_TABLES = frozenset(
    {"procrastinate_jobs", "procrastinate_events", "procrastinate_periodic_defers", "procrastinate_workers"}
)
KG_TABLES = frozenset({"kg_configs", "kg_pending_runs", "kg_builds"})
RETENTION_TABLES = frozenset({"blob_deletions"})
RUN_TABLES = frozenset({"workers", "worker_projects", "worker_pairings", "runs", "run_events", "run_inbox"})
NOTIFICATION_TABLES = frozenset({"decisions", "notifications", "notification_channels", "notification_deliveries"})
CREDENTIAL_TABLES = frozenset({"secrets", "secret_bindings", "credential_leases"})
CURATOR_TABLES = frozenset({"charters", "schedules"})
DIGEST_TABLES = frozenset({"session_digests", "run_tool_stats"})
REVIEW_TABLES = frozenset({"curator_figures", "findings", "proposals"})
BRIEF_TABLES = frozenset({"curator_briefs", "channel_link_codes"})
CHANGE_TABLES = frozenset({"curator_changes", "curator_repo_checks"})
LEDGER_TABLES = frozenset({"curator_ledger"})
ACCOUNT_TABLES = frozenset({"accounts", "account_policies", "run_accounts"})
PROFILE_TABLES = frozenset({"agent_profiles", "agent_profile_versions"})
CHAT_TABLES = frozenset({"chats", "chat_members", "chat_messages", "chat_mentions", "chat_reactions", "chat_events"})
PLUGIN_TABLES = frozenset({"plugins", "plugin_versions"})
PLUGIN_PROJECT_TABLES = frozenset({"project_plugins", "plugin_configs", "run_plugins", "project_plugin_pins"})
PLUGIN_BACKEND_TABLES = frozenset({"plugin_tokens", "plugin_backends"})
SETTINGS_TABLES = frozenset({"hub_settings"})
PLUGIN_POINT_TABLES = frozenset({"plugin_deliveries"})
AGENT_TYPE_TABLES = frozenset({"project_agent_types"})
BUILDER_TABLES = frozenset({"builder_proposals"})
TRIAGE_TABLES = frozenset({"triage_chats", "run_triage"})
SRS_TABLES = frozenset(
    {
        "srs_documents",
        "srs_versions",
        "srs_texts",
        "srs_items",
        "srs_codes",
        "srs_item_versions",
        "srs_refs",
        "srs_reviews",
        "srs_comments",
    }
)
TASKS_TABLES = frozenset(
    {"tasks_sprints", "tasks_items", "tasks_people", "tasks_links", "tasks_events", "tasks_comments"}
)
TRANSCRIPT_TABLES = frozenset({"session_transcripts", "transcript_parts"})
FACET_TABLES = frozenset({"session_facets"})
KG_HEALTH_TABLES = frozenset({"kg_source_files", "kg_health"})
REPLAY_TABLES = frozenset({"replay_tasks", "curator_replays"})
HISTORY_TABLES = frozenset({"history_runs", "facet_clusters"})
SEARCH_TABLES = frozenset({"history_lines", "history_indexed", "curator_playbook", "curator_playbook_deltas"})
NIGHTLY_TABLES = frozenset({"hub_nightly"})
RELEASE_TABLES = frozenset({"release_schedules", "release_cycles", "release_runs", "release_tags", "release_checks"})
USER_EMAIL_TABLES = frozenset({"user_emails"})
SRS_FINDING_TABLES = frozenset({"srs_findings"})
SRS_SETTLE_TABLES = frozenset({"srs_settle_chats"})
SRS_APPROVAL_TASK_TABLES = frozenset({"srs_approval_tasks"})
SRS_USE_CASE_REVIEW_TABLES = frozenset({"srs_use_case_reviews"})
AGENT_QUESTION_TABLES = frozenset({"agent_questions"})
CANVAS_TABLES = frozenset({"canvas_canvases", "canvas_claims", "canvas_claim_revs", "canvas_evidence"})
SIGNAL_TABLES = frozenset({"signal_keys", "signals", "signal_ingest_keys"})
CANVAS_PROPOSAL_TABLES = frozenset({"canvas_proposals"})
CANVAS_JUDGING_TABLES = frozenset({"canvas_judgings"})
CANVAS_BASELINE_TABLES = frozenset({"canvas_baselines", "canvas_baseline_items", "hub_events"})
POLICY_TABLES = frozenset({"autonomy_policies"})
MERGE_TABLES = frozenset({"merge_queue", "merge_events"})
SAMPLE_TABLES = frozenset({"merge_samples"})
BREAKER_TABLES = frozenset({"merge_breakers"})
TASKS_BLOCKER_TABLES = frozenset({"tasks_blockers"})
PM_TABLES = frozenset({"pm_sends"})
OUTPUT_TABLES = frozenset({"run_outputs", "run_output_links"})
MUTE_TABLES = frozenset({"notification_mutes"})
GOAL_TABLES = frozenset({"goals", "goal_revisions"})
LOOP_TABLES = frozenset({"loop_states", "loop_items", "loop_item_events"})
PLUGIN_NOTICE_TABLES = frozenset({"plugin_notice_keys"})
ORG_TABLES = frozenset({"org_units", "org_seats", "autonomy_ceilings"})
SHARE_TABLES = frozenset({"credential_shares", "credential_share_projects"})
WORKER_SHARE_TABLES = frozenset({"worker_shares"})
ATTACHMENT_TABLES = frozenset({"attachments", "run_inbox_attachments"})
INVITE_TABLES = frozenset({"invites"})
AUTONOMY_LEVEL_TABLES = frozenset({"autonomy_prefs"})
AUTONOMY_STOP_TABLES = frozenset({"autonomy_stops"})
BROWSER_TABLES = frozenset({"browser_identities"})
CRM_TABLES = frozenset({"crm_contacts", "crm_touchpoints", "crm_stage_history", "crm_cursors", "crm_deletions"})
MARKETING_TABLES = frozenset(
    {
        "marketing_channels",
        "marketing_posts",
        "marketing_budget",
        "marketing_denylist",
        "marketing_state",
        "marketing_metrics",
    }
)
GROWTH_TABLES = frozenset({"marketing_replies", "crm_invites_sent"})
PROBE_TABLES = frozenset({"curator_probes"})
PROBE_RUN_TABLES = frozenset({"curator_probe_runs"})
PROBLEM_TABLES = frozenset({"problems", "problem_revisions"})
PROBLEM_EVIDENCE_TABLES = frozenset({"problem_evidence"})
INTAKE_TABLES = frozenset({"intakes"})
OPPORTUNITY_TABLES = frozenset(
    {"opportunities", "opportunity_revisions", "opportunity_answers", "opportunity_evidence"}
)
KG_REVIEW_TABLES = frozenset({"kg_review_dismissals"})
KG_DECISION_TABLES = frozenset({"kg_decisions", "kg_decision_events"})
RETIRED_PLUGIN_TABLES = frozenset({"retired_project_plugins"})
MARKET_TABLES = frozenset({"market_sources", "plugin_publishers", "market_install_requests"})
SELLER_TABLES = frozenset(
    {"hub_identity", "market_listings", "market_bundles", "market_orders", "market_payouts", "market_purchases"}
)
POOL_TABLES = frozenset({"worker_pools", "worker_pool_projects", "worker_join_tokens"})
PROVIDER_ACCOUNT_TABLES = frozenset({"provider_accounts"})
PUSH_TABLES = frozenset({"push_devices", "notification_preferences"})
TODAY_TABLES = frozenset({"today_marks"})
DOCS_TABLES = frozenset({"docs_documents", "docs_versions", "docs_images", "docs_version_images"})
CHAT_BRIDGE_TABLES = frozenset({"chat_bridges", "chat_bridge_codes", "chat_bridge_messages"})
PLUGIN_RECORD_TABLES = frozenset({"plugin_records", "plugin_record_leases"})


def plugin_version_tables() -> frozenset[str]:
    from evo_agents.hub.plugin import schema as plugin_schema

    return frozenset(chain.version_table for chain in plugin_schema.chains())


def plugin_chain_tables() -> frozenset[str]:
    from evo_agents.hub.plugin import schema as plugin_schema

    return plugin_version_tables() | plugin_schema.installed_tables()


def plugin_revision_count() -> int:
    from evo_agents.hub.plugin import schema as plugin_schema

    return sum(len(list(plugin_schema.versions_directory(chain).glob("[0-9]*.py"))) for chain in plugin_schema.chains())


HUB_ENV = ("EVO_HUB_",)
AWAY = "_away"
END_EVERY = 0.05
TEMPLATE_EVERY = 10
WHOLE_CHAIN_KEY = 0x65766F2D63686E
OWNER_PREFIX = "evo_hub_test_"
OWNER_NAME = re.compile(
    rf"^{OWNER_PREFIX}(?:(?P<at>[0-9a-f]{{8}})_(?P<host>[0-9a-f]{{6}})_(?P<pid>[0-9a-f]+)_)?[0-9a-f]{{12}}$"
)
HOST = hashlib.sha256(socket.gethostname().encode()).hexdigest()[:6]
STALE_AFTER_SECONDS = 6 * 60 * 60
PID_PROBE_SENDS_CTRL_C = os.name == "nt"


@dataclass(frozen=True)
class Database:
    name: str
    password: str
    dsn: str
    admin_dsn: str


def admin(dsn: str = DSN):
    import psycopg

    return psycopg.connect(dsn, autocommit=True, connect_timeout=5)


def admin_engine(dsn: str = DSN):
    if dsn not in _ADMIN_ENGINES:
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool

        _ADMIN_ENGINES[dsn] = create_engine(
            "postgresql+psycopg://", creator=lambda: admin(dsn), poolclass=NullPool, isolation_level="AUTOCOMMIT"
        )
    return _ADMIN_ENGINES[dsn]


_ADMIN_ENGINES: dict = {}


def _activity():
    from sqlalchemy import Text, column, table

    return table("pg_stat_activity", column("pid"), column("datname", Text))


def wait_ready(timeout: float = READY_TIMEOUT) -> None:
    from sqlalchemy import literal, select
    from sqlalchemy.exc import OperationalError

    deadline = time.monotonic() + timeout
    while True:
        try:
            with admin_engine().connect() as conn:
                conn.execute(select(literal(1)))
            return
        except OperationalError as exc:
            if time.monotonic() >= deadline:
                pytest.fail(f"Postgres at EVO_HUB_TEST_DSN not ready after {timeout:.0f}s: {exc.orig}")
            time.sleep(0.5)


def owner_name(at: float | None = None, pid: int | None = None, host: str = HOST) -> str:
    at = time.time() if at is None else at
    pid = os.getpid() if pid is None else pid
    return f"{OWNER_PREFIX}{int(at):08x}_{host}_{pid:x}_{secrets.token_hex(6)}"


def _new_owner(conn, name: str | None = None) -> tuple[str, str]:
    from psycopg import sql

    name = name or owner_name()
    password = f"Pw{secrets.token_hex(16)}"
    conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(name), sql.Literal(password)))
    return name, password


def _database(name: str, password: str) -> Database:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    params = conninfo_to_dict(DSN)
    host = quote(params.get("host") or "localhost", safe="")
    port = params.get("port") or "5432"
    dsn = f"postgresql://{name}:{password}@{host}:{port}/{name}"
    return Database(name, password, dsn, make_conninfo(DSN, dbname=name))


def create_database(name: str | None = None) -> Database:
    from psycopg import sql

    with admin() as conn:
        name, password = _new_owner(conn, name)
        conn.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(name), sql.Identifier(name)))
    return _database(name, password)


def make_template(db: Database) -> None:
    from psycopg import sql

    if left := wait_no_backends(db.name):
        pytest.fail(f"{left} connection(s) to the template {db.name} still open after migrating it")
    with admin() as conn:
        conn.execute(sql.SQL("ALTER DATABASE {} OWNER TO CURRENT_USER").format(sql.Identifier(db.name)))


def clone_database(template: Database) -> Database:
    with admin() as conn:
        name, password = _new_owner(conn)
    db = _database(name, password)
    _create_copy(db, template)
    return db


def copy_into(db: Database, template: Database) -> None:
    from psycopg import sql

    with admin() as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db.name)))
    _create_copy(db, template)


def _create_copy(db: Database, template: Database) -> None:
    from psycopg import sql

    with admin() as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE {}").format(
                sql.Identifier(db.name), sql.Identifier(db.name), sql.Identifier(template.name)
            )
        )
    with admin(db.admin_dsn) as conn:
        conn.execute(
            sql.SQL("REASSIGN OWNED BY {} TO {}").format(sql.Identifier(template.name), sql.Identifier(db.name))
        )


def move(
    db: Database, revision: str, *, down: bool = False, in_steps: bool = False, keep_queue: bool = False
) -> tuple[str, ...]:
    from alembic.runtime.environment import EnvironmentContext

    from evo_agents.hub import migrate as hub_migrate

    script = _script()

    def steps(current, context):
        return script._downgrade_revs(revision, current) if down else script._upgrade_revs(revision, current)

    applied: list[str] = []
    engine = hub_migrate._engine(db.dsn)
    try:
        with engine.connect() as conn:
            if down and not keep_queue:
                _empty_the_queue(conn, revision)
            config = hub_migrate.alembic_config()
            config.attributes.update(connection=conn, applied=applied, transaction_per_migration=in_steps)
            with EnvironmentContext(config, script, fn=steps, destination_rev=revision):
                script.run_env()
    finally:
        engine.dispose()
    return tuple(applied)


QUEUE_REVISION = "0298"


def _empty_the_queue(conn, revision: str) -> None:
    from sqlalchemy import column, delete, select, table

    version = table("alembic_version", column("version_num"))
    (current,) = conn.execute(select(version.c.version_num)).one()
    if current >= QUEUE_REVISION and (revision == "base" or revision < QUEUE_REVISION):
        conn.execute(delete(table("procrastinate_jobs")))
    conn.commit()


def migrate_in_steps(db: Database, revision: str = "head", *, down: bool = False) -> tuple[str, ...]:
    return move(db, revision, down=down, in_steps=True)


@functools.cache
def _script():
    from alembic.script import ScriptDirectory

    from evo_agents.hub.migrate import alembic_config

    return ScriptDirectory.from_config(alembic_config())


@functools.cache
def revisions() -> tuple[str, ...]:
    return tuple(reversed([revision.revision for revision in _script().walk_revisions()]))


_REVISION_TEMPLATES: dict[str, Database] = {}


def revision_template(revision: str) -> Database:
    chain = revisions()
    revision = chain[-1] if revision == "head" else revision
    if revision in _REVISION_TEMPLATES:
        return _REVISION_TEMPLATES[revision]
    below = [rev for rev in chain[: chain.index(revision)] if rev in _REVISION_TEMPLATES]
    db = clone_database(_REVISION_TEMPLATES[below[-1]]) if below else create_database()
    try:
        migrate_in_steps(db, revision)
        make_template(db)
    except BaseException:
        drop_database(db)
        raise
    _REVISION_TEMPLATES[revision] = db
    return db


def template_below(revision: str) -> tuple[str, Database] | None:
    chain = revisions()
    at = len(chain) - 1 if revision == "head" else chain.index(revision)
    if at != len(chain) - 1:
        at = (at + 1) // TEMPLATE_EVERY * TEMPLATE_EVERY - 1
    if at < 0:
        return None
    return chain[at], revision_template(chain[at])


def drop_revision_templates() -> None:
    while _REVISION_TEMPLATES:
        drop_database(_REVISION_TEMPLATES.popitem()[1])


@contextmanager
def one_whole_chain():
    from sqlalchemy import BigInteger, func, literal, select

    key = literal(WHOLE_CHAIN_KEY, BigInteger)
    with admin_engine().connect() as conn:
        conn.execute(select(func.pg_advisory_lock(key)))
        try:
            yield
        finally:
            conn.execute(select(func.pg_advisory_unlock(key)))


def drop_database(db: Database) -> None:
    from psycopg import sql

    with admin() as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db.name)))
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db.name + AWAY)))
        conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(db.name)))


def _alive(pid: int) -> bool:
    if PID_PROBE_SENDS_CTRL_C:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _created(conn, oid: int) -> float | None:
    from sqlalchemy import func, literal, select

    stat = func.pg_stat_file(f"base/{oid}/PG_VERSION", literal(True)).table_valued("modification")
    modified = conn.execute(select(stat.c.modification)).scalar_one_or_none()
    return modified.timestamp() if modified else None


def _stale(conn, name: str, oid: int | None, now: float) -> bool:
    match = OWNER_NAME.match(name)
    if match is None:
        return False
    if match["at"] is None:
        created = _created(conn, oid) if oid is not None else None
        return created is not None and now - created > STALE_AFTER_SECONDS
    if now - int(match["at"], 16) > STALE_AFTER_SECONDS:
        return True
    return match["host"] == HOST and not _alive(int(match["pid"], 16))


def sweep_stale(now: float | None = None, only: frozenset[str] | None = None) -> list[str]:
    from psycopg import errors, sql
    from sqlalchemy import Text, column, select, table
    from sqlalchemy.exc import OperationalError

    now = time.time() if now is None else now
    databases = table("pg_database", column("oid"), column("datname", Text))
    roles = table("pg_roles", column("rolname", Text))
    activity = _activity()
    try:
        with admin_engine().connect() as conn:
            oids = dict(
                conn.execute(
                    select(databases.c.datname, databases.c.oid).where(
                        databases.c.datname.startswith(OWNER_PREFIX, autoescape=True)
                    )
                ).all()
            )
            owners = set(
                conn.execute(
                    select(roles.c.rolname).where(roles.c.rolname.startswith(OWNER_PREFIX, autoescape=True))
                ).scalars()
            )
            busy = set(
                conn.execute(
                    select(activity.c.datname).where(activity.c.datname.startswith(OWNER_PREFIX, autoescape=True))
                ).scalars()
            )
            names = owners | {name.removesuffix(AWAY) for name in oids}
            if only is not None:
                names &= only
            stale = [
                name
                for name in sorted(names)
                if not busy & {name, name + AWAY} and _stale(conn, name, oids.get(name, oids.get(name + AWAY)), now)
            ]
    except OperationalError:
        return []
    dropped = []
    with admin() as conn:
        for name in stale:
            try:
                for database in (name, name + AWAY):
                    conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database)))
                conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))
            except (errors.ObjectInUse, errors.DependentObjectsStillExist):
                continue
            dropped.append(name)
    return dropped


def backends(name: str) -> int:
    from sqlalchemy import func, select

    activity = _activity()
    with admin_engine().connect() as conn:
        return conn.execute(select(func.count()).select_from(activity).where(activity.c.datname == name)).scalar_one()


def wait_no_backends(name: str, timeout: float = 5.0) -> int:
    deadline = time.monotonic() + timeout
    while (left := backends(name)) and time.monotonic() < deadline:
        time.sleep(0.1)
    return left


def _end_backends(name: str) -> None:
    from sqlalchemy import func, select

    activity = _activity()
    with admin_engine().connect() as conn:
        conn.execute(
            select(func.pg_terminate_backend(activity.c.pid)).where(
                activity.c.datname == name, activity.c.pid != func.pg_backend_pid()
            )
        )


def set_reachable(db: Database, reachable: bool) -> None:
    from psycopg import sql

    name, away = sql.Identifier(db.name), sql.Identifier(db.name + AWAY)
    with admin() as conn:
        if reachable:
            conn.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE {}").format(name, name, away))
            conn.execute(sql.SQL("DROP DATABASE {}").format(away))
            return
        copied = threading.Event()

        def end_until_copied() -> None:
            while not copied.is_set():
                _end_backends(db.name)
                copied.wait(END_EVERY)

        ender = threading.Thread(target=end_until_copied, name=f"end-{db.name}", daemon=True)
        ender.start()
        try:
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {} ALLOW_CONNECTIONS false").format(away, name))
        finally:
            copied.set()
            ender.join()
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(name))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(HUB_ENV) and k != "PGPASSWORD"}
    env.update(extra)
    if os.name == "nt" and "HOME" in extra:
        env["USERPROFILE"] = extra["HOME"]
    return env


def cli(args: list[str], env: dict[str, str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "evo_agents", *args], env=env, capture_output=True, text=True, timeout=timeout
    )


def log_lines(stderr: str) -> list[dict]:
    lines = []
    for line in stderr.splitlines():
        if line.strip():
            try:
                lines.append(json.loads(line))
            except ValueError:
                pytest.fail(f"stderr line is not a JSON object: {line!r}")
    return lines
