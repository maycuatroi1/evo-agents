"""Migrations: a fresh database gets the sixty-five hub tables, a second run changes nothing, processes that start
together apply each revision once, a database at 0001 with rows in it moves to 0002, and a database the code
cannot read is refused. Then the constraints schemas 0001 and 0002 promise. Schemas 0009 and 0010 have their checks in
``tests.hub.test_run_tables``, 0011 in ``tests.hub.test_sealing``, 0012 in ``tests.hub.test_curator``, 0013 in
``tests.hub.test_session_digests``, 0014 in ``tests.hub.test_review_runs``, 0015 in ``tests.hub.test_brief``, 0017 in
``tests.hub.test_curator_changes``, 0018 in ``tests.hub.test_curator_ledger``.

A test of one revision starts from a copy of a template near the revision before it, which the pytest process migrated
once (``move_to``), and goes on to head one revision a transaction (``pg.migrate_in_steps``); the few tests that
migrate the whole chain in one transaction take turns on the server (``migrate`` here, ``whole_chain``). That keeps
the module fast and lets it run under ``pytest -n auto``."""

import ast
import re
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from alembic.script import ScriptDirectory
from psycopg import errors
from sqlalchemy import (
    Boolean,
    MetaData,
    Text,
    cast,
    column,
    delete,
    func,
    insert,
    literal,
    not_,
    null,
    select,
    table,
    union_all,
    update,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, REGCLASS
from sqlalchemy.exc import OperationalError

from evo_agents.hub import decision_asks
from evo_agents.hub import migrate as hub_migrate
from evo_agents.hub.migrate import LOCK_KEY, MigrationError, alembic_config, head_revision, revisions
from evo_agents.hub.tables import core as hub_tables

# Every test here gets an empty database of its own, not the copy of the migrated template: it migrates it, or move_to
# makes it a copy of a template below the revision the test starts from.
pytestmark = pytest.mark.empty_db

TABLES = {
    "users",
    "tokens",
    "projects",
    "project_repos",
    "project_sinks",
    "grants",
    "memories",
    "memory_revisions",
    "plans",
    "plan_revisions",
    "skills",
    "skill_versions",
    "kg_ingests",
    "audit",
}
TABLES |= pg.BLOB_TABLES | pg.QUEUE_TABLES  # migration 0004
TABLES |= pg.KG_TABLES  # migration 0006
TABLES |= pg.RETENTION_TABLES  # migration 0008
TABLES |= pg.RUN_TABLES  # migration 0009
TABLES |= pg.NOTIFICATION_TABLES  # migration 0010
TABLES |= pg.CREDENTIAL_TABLES  # migration 0011
TABLES |= pg.CURATOR_TABLES  # migration 0012
TABLES |= pg.DIGEST_TABLES  # migration 0013
TABLES |= pg.REVIEW_TABLES  # migration 0014
TABLES |= pg.BRIEF_TABLES  # migration 0015
TABLES |= pg.CHANGE_TABLES  # migration 0017
TABLES |= pg.LEDGER_TABLES  # migration 0018
TABLES |= pg.ACCOUNT_TABLES  # migration 0027
TABLES |= pg.PROFILE_TABLES  # migration 0030
TABLES |= pg.CHAT_TABLES  # migration 0031
TABLES |= pg.PLUGIN_TABLES  # migration 0034
TABLES |= pg.PLUGIN_PROJECT_TABLES  # migration 0035
TABLES |= pg.PLUGIN_BACKEND_TABLES  # migration 0036
TABLES |= pg.SETTINGS_TABLES  # migration 0037
TABLES |= pg.PLUGIN_POINT_TABLES  # migration 0038
TABLES |= pg.AGENT_TYPE_TABLES  # migration 0042
TABLES |= pg.BUILDER_TABLES  # migration 0043
TABLES |= pg.TRIAGE_TABLES  # migration 0044
TABLES |= pg.SRS_TABLES  # migration 0046
TABLES |= pg.TASKS_TABLES  # migration 0047
TABLES |= pg.TRANSCRIPT_TABLES  # migration 0052
TABLES |= pg.FACET_TABLES  # migration 0054
TABLES |= pg.KG_HEALTH_TABLES  # migration 0055
TABLES |= pg.REPLAY_TABLES  # migration 0056
TABLES |= pg.HISTORY_TABLES  # migration 0059
TABLES |= pg.SEARCH_TABLES  # migration 0060
TABLES |= pg.NIGHTLY_TABLES  # migration 0065
TABLES |= pg.RELEASE_TABLES  # migration 0067
TABLES |= pg.USER_EMAIL_TABLES  # migration 0068
TABLES |= pg.SRS_FINDING_TABLES  # migration 0069
TABLES |= pg.SRS_SETTLE_TABLES  # migration 0070
TABLES |= pg.SRS_APPROVAL_TASK_TABLES  # migration 0071
TABLES |= pg.CANVAS_TABLES  # migration 0073
TABLES |= pg.SIGNAL_TABLES  # migration 0074
TABLES |= pg.CANVAS_PROPOSAL_TABLES  # migration 0075
TABLES |= pg.CANVAS_JUDGING_TABLES  # migration 0076
TABLES |= pg.CANVAS_BASELINE_TABLES  # migration 0077
TABLES |= pg.POLICY_TABLES  # migration 0079
TABLES |= pg.MERGE_TABLES  # migration 0081
TABLES |= pg.SAMPLE_TABLES  # migration 0083
TABLES |= pg.BREAKER_TABLES  # migration 0084
TABLES |= pg.TASKS_BLOCKER_TABLES  # migration 0085
TABLES |= pg.PM_TABLES  # migration 0086
TABLES |= pg.OUTPUT_TABLES  # migration 0089
TABLES |= pg.MUTE_TABLES  # migration 0090
TABLES |= pg.GOAL_TABLES  # migration 0091
TABLES |= pg.LOOP_TABLES  # migration 0093
TABLES |= pg.PLUGIN_NOTICE_TABLES  # migration 0097
TABLES |= pg.SRS_USE_CASE_REVIEW_TABLES  # migration 0098
TABLES |= pg.ORG_TABLES  # migration 0099
TABLES |= pg.AGENT_QUESTION_TABLES  # migration 0100
TABLES |= pg.SHARE_TABLES  # migration 0105
TABLES |= pg.WORKER_SHARE_TABLES  # migration 0107
TABLES |= pg.ATTACHMENT_TABLES  # migration 0109
TABLES |= pg.INVITE_TABLES  # migration 0110
TABLES |= pg.AUTONOMY_LEVEL_TABLES  # migration 0112
TABLES |= pg.AUTONOMY_STOP_TABLES  # migration 0116
TABLES |= pg.BROWSER_TABLES  # migration 0117
TABLES |= pg.CRM_TABLES  # migration 0124
TABLES |= pg.MARKETING_TABLES  # migration 0125
TABLES |= pg.GROWTH_TABLES  # migration 0127
TABLES |= pg.PROBE_TABLES  # migration 0130
TABLES |= pg.PROBE_RUN_TABLES  # migration 0131
TABLES |= pg.PROBLEM_TABLES  # migration 0134
TABLES |= pg.PROBLEM_EVIDENCE_TABLES  # migration 0137
TABLES |= pg.INTAKE_TABLES  # migration 0138
TABLES |= pg.KG_REVIEW_TABLES  # migration 0141
TABLES |= pg.KG_DECISION_TABLES  # migration 0142
TABLES |= pg.OPPORTUNITY_TABLES  # migration 0143
TABLES |= pg.RETIRED_PLUGIN_TABLES  # migration 0147
TABLES |= pg.POOL_TABLES  # migration 0148
TABLES |= pg.PROVIDER_ACCOUNT_TABLES  # migration 0151
TABLES |= pg.MARKET_TABLES  # migration 0154
TABLES |= pg.PUSH_TABLES  # migration 0156
TABLES |= pg.TODAY_TABLES  # migration 0158
TABLES |= pg.SELLER_TABLES  # migration 0159
TABLES |= pg.DOCS_TABLES  # migration 0163
TABLES |= pg.CHAT_BRIDGE_TABLES  # migration 0165
TABLES |= pg.PLUGIN_RECORD_TABLES  # migration 0169
TABLES |= {"srs_delivery", "srs_baselines", "context_answer_loads"}  # migrations 0172, 0173 and 0175
TABLES |= {"kg_query_labels"}  # migration 0178
TABLES |= {"kg_eval_sets"}  # migration 0179
TABLES |= {"kg_semantic"}  # migration 0181
TABLES |= {"kg_optimize_runs"}  # migration 0182
TABLES |= {"merge_checks"}  # migration 0187
TABLES |= {"proposal_threads"}  # migration 0188
TABLES |= {"account_pools", "account_pool_members"}  # migration 0191
TABLES |= {"guard_terms", "guard_targets"}  # migration 0192
TABLES |= {"kg_settings", "kg_settings_changes"}  # migration 0196
TABLES |= {"kg_init_runs"}  # migration 0197
TABLES |= {"kg_uploads"}  # migration 0200
TABLES |= {"plugin_cron"}  # migration 0203
TABLES |= {"kg_answer_jobs", "kg_answers"}  # migration 0207
TABLES |= {"run_spend"}  # migration 0210
TABLES |= {"kg_entity_map_runs"}  # migration 0212
TABLES |= {"kg_named_graphs"}  # migration 0216
TABLES |= {"agent_systems", "agent_system_revisions"}  # migration 0217
TABLES |= {"system_traces", "system_spans", "agent_ask_briefs"}  # migration 0218
TABLES |= {"orchestrator_threads"}  # migration 0221
TABLES |= {"srs_use_case_revisions", "srs_use_case_releases"}  # migration 0226
TABLES |= {"chat_label_shares"}  # migration 0229
TABLES |= {"workflow_run_reads"}  # migration 0236
TABLES |= {"plan_run_choices"}  # migration 0238
TABLES |= {"ops_cursors", "ops_batches", "ops_items"}  # migration 0240
TABLES |= {"cron_jobs", "cron_fires"}  # migration 0243
TABLES |= {"kg_corpus_items", "kg_memo_entries", "kg_nodes", "kg_edges", "kg_text_rows", "kg_provenance"}  # 0248
TABLES |= {
    "kg_asked",
    "kg_review_rows",
    "kg_embeddings",
    "kg_graph_heads",
    "kg_branches",
    "kg_branch_ops",
}  # migration 0248
TABLES |= {"kg_vector_cache"}  # migration 0254
TABLES |= {
    "curator_change_repos",
    "curator_evolve_runs",
    "curator_evolve_candidates",
    "curator_evolve_arm_cache",
}  # migration 0256
TABLES |= {"auth_apps", "app_identities"}  # migration 0262
TABLES |= {"member_tasks", "project_webhooks", "webhook_deliveries"}  # migration 0263
TABLES |= {"dlp_policies", "dlp_counts"}  # migration 0264
TABLES |= {"cron_offers"}  # migration 0274
TABLES |= {"machine_samples"}  # migration 0278
TABLES |= {"machine_stops"}  # migration 0279
TABLES |= {"remote_outages"}  # migration 0281
TABLES |= {"secret_scrubs"}  # migration 0285
TABLES |= {"secret_transfers"}  # migration 0289
TABLES |= {"project_networks"}  # migration 0290
TABLES |= {"srs_acceptance_results"}  # migration 0291
TABLES |= {"decision_rules"}  # migration 0293
TABLES |= {"rules", "rule_revisions", "rule_recurrences"}  # migration 0294
TABLES |= {"rule_loads"}  # migration 0296
TABLES |= {"project_notification_defaults"}  # migration 0300
ALL = revisions()  # every revision the package ships, in order
HEAD = ALL[-1]
# The catalogs the tests read, as much of each as they use.
INFO_TABLES = table("tables", column("table_schema", Text), column("table_name", Text), schema="information_schema")
INFO_COLUMNS = table(
    "columns",
    column("table_schema", Text),
    column("table_name", Text),
    column("column_name", Text),
    column("data_type", Text),
    column("is_nullable", Text),
    column("column_default", Text),
    schema="information_schema",
)
PG_CONSTRAINT = table(
    "pg_constraint", column("oid"), column("conrelid"), column("conname", Text), column("connamespace")
)
PG_INDEXES = table("pg_indexes", column("schemaname", Text), column("indexdef", Text))
PG_TRIGGER = table("pg_trigger", column("tgrelid"), column("tgname", Text), column("tgisinternal", Boolean))
PG_PROC = table("pg_proc", column("proname", Text))
ALEMBIC_VERSION = table("alembic_version", column("version_num", Text))


def _snapshot():
    """Every column, constraint, index and trigger of the public schema and the revision, one (kind, text) row each,
    sorted: two databases with the same rows have the same schema."""
    columns, constraints, triggers = INFO_COLUMNS.c, PG_CONSTRAINT.c, PG_TRIGGER.c
    column_text = (
        columns.table_name
        + "."
        + columns.column_name
        + " "
        + columns.data_type
        + " "
        + columns.is_nullable
        + " "
        + func.coalesce(columns.column_default, "")
    )
    constraint_text = (
        cast(cast(constraints.conrelid, REGCLASS), Text)
        + " "
        + constraints.conname
        + " "
        + func.pg_get_constraintdef(constraints.oid, type_=Text)
    )
    trigger_text = cast(cast(triggers.tgrelid, REGCLASS), Text) + " " + triggers.tgname
    snapshot = union_all(
        select(literal("column", Text).label("kind"), column_text.label("item")).where(
            columns.table_schema == "public"
        ),
        select(literal("constraint", Text), constraint_text).where(
            constraints.connamespace == func.to_regnamespace("public")
        ),
        select(literal("index", Text), PG_INDEXES.c.indexdef).where(PG_INDEXES.c.schemaname == "public"),
        select(literal("trigger", Text), trigger_text).where(not_(triggers.tgisinternal)),
        select(literal("revision", Text), ALEMBIC_VERSION.c.version_num),
    )
    return snapshot.order_by(snapshot.selected_columns.kind, snapshot.selected_columns.item)


SNAPSHOT = _snapshot()


def query(db, statement) -> list[tuple]:
    """The rows of ``statement``, a Core statement, as tuples, run as the database's owner."""
    return live.sql(db, statement)


def migrate(dsn: str, **kwargs) -> hub_migrate.MigrationResult:
    """``evo_agents.hub.migrate.migrate`` in its turn on the server (``pg.one_whole_chain``): from an empty database,
    or from 0001, it migrates the whole chain in one transaction."""
    with pg.one_whole_chain():
        return hub_migrate.migrate(dsn, **kwargs)


def tables(db) -> set[str]:
    return {row[0] for row in query(db, select(INFO_TABLES.c.table_name).where(INFO_TABLES.c.table_schema == "public"))}


def plugin_tables(db, *names: str) -> SimpleNamespace:
    """The tables ``names`` as the database holds them at the revision the test moved it to: tables the hub's chain
    made and a core plugin now keeps (``evo_agents.hub.migrations.owned``), which the hub's metadata no longer holds."""
    metadata = MetaData()
    with live.engine(db).connect() as conn:
        metadata.reflect(conn, only=names)
    return SimpleNamespace(**metadata.tables)


def test_a_fresh_database_gets_the_two_hundred_and_eighty_two_tables(hub_db):
    assert len(TABLES) == 282  # the name of this test counts them: a new table renames it
    result = migrate(hub_db.dsn)
    assert result.before == ()
    assert result.applied == ALL and result.after == (head_revision(),) == (HEAD,)
    assert tables(hub_db) == TABLES | {"alembic_version"} | pg.plugin_chain_tables()
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [(HEAD,)]
    # skills and skill_versions keep metadata and the blob key, never the bundle's bytes: the only bytes the hub keeps
    # are the sealed values of credentials (0011) and their nonces, the sealed tokens of OAuth accounts (0066), the
    # sealed data keys of browser profiles (0117), whose profiles are in the bucket, sealed, and the screenshot (at
    # most 2 MiB) a browser script took of a marketing post (0126), the value of a scrub, sealed until its scan
    # ends (0285), and the public key and sealed private key of a request to copy a secret here (0289)
    columns = INFO_COLUMNS.c
    public = select(columns.table_name, columns.column_name).where(columns.table_schema == "public")
    assert sorted(query(hub_db, public.where(columns.data_type == "bytea"))) == [
        ("accounts", "oauth_nonce"),
        ("accounts", "oauth_sealed"),
        ("browser_identities", "key_nonce"),
        ("browser_identities", "previous_key_nonce"),
        ("browser_identities", "previous_sealed_key"),
        ("browser_identities", "sealed_key"),
        ("credential_leases", "nonce"),
        ("credential_leases", "sealed_value"),
        ("credential_leases", "token_hash"),
        ("kg_embeddings", "vector"),  # a float16 vector, as the store file's node_vec holds it
        ("kg_vector_cache", "vector"),  # the same, kept by digest of its text for the next build (0254)
        ("marketing_posts", "screenshot"),
        ("secret_scrubs", "nonce"),
        ("secret_scrubs", "sealed"),
        ("secret_transfers", "nonce"),
        ("secret_transfers", "public_key"),
        ("secret_transfers", "sealed_key"),
        ("secrets", "nonce"),
        ("secrets", "sealed"),
    ]
    assert {row[1] for row in query(hub_db, public.where(columns.table_name == "skill_versions"))} >= {
        "sha256",
        "size",
        "r2_key",
    }


def test_a_second_migrate_changes_nothing(hub_db):
    move_to(hub_db, "head")
    migrate(hub_db.dsn)  # the hub's chain is at head: this runs the installed core plugins' chains
    before = query(hub_db, SNAPSHOT)
    result = migrate(hub_db.dsn)
    assert (result.before, result.applied, result.after) == ((HEAD,), (), (HEAD,))
    assert query(hub_db, SNAPSHOT) == before

    run = pg.cli(["hub", "migrate"], env=pg.clean_env(EVO_HUB_DSN=hub_db.dsn))
    assert run.returncode == 0, run.stderr
    messages = [line["msg"] for line in pg.log_lines(run.stderr)]
    assert "schema already at head" in messages
    assert not any(m.startswith("Running upgrade") for m in messages)
    assert query(hub_db, SNAPSHOT) == before


def outcome(lines: list[dict]) -> dict:
    """The line where a migrate process says what it did."""
    (line,) = [line for line in lines if line["msg"] in ("migrations applied", "schema already at head")]
    return line


def test_two_processes_migrating_at_once_both_exit_zero_and_apply_once(hub_db, whole_chain, tmp_path):
    env = pg.clean_env(EVO_HUB_DSN=hub_db.dsn)
    # Each process writes to files, not pipes: the whole chain logs more than a pipe holds (66 KB at v0.65.4), and the
    # process migrating would block on a pipe nobody reads while the test waits on the other, which waits on its lock.
    streams = [(tmp_path / f"{i}.out", tmp_path / f"{i}.err") for i in range(2)]
    # Hold the lock until both processes wait for it, so they really race for it when it is released.
    with live.connect(hub_db) as holder:
        holder.execute(select(func.pg_advisory_lock(LOCK_KEY)))
        procs = []
        for out, err in streams:
            with out.open("wb") as stdout, err.open("wb") as stderr:
                procs.append(
                    subprocess.Popen(
                        [sys.executable, "-m", "evo_agents", "hub", "migrate"], env=env, stdout=stdout, stderr=stderr
                    )
                )
        deadline = time.monotonic() + 60
        while sum("waiting for the migration lock" in err.read_text(encoding="utf-8") for _, err in streams) < 2:
            assert time.monotonic() < deadline, "the two migrate processes never queued on the lock"
            assert all(p.poll() is None for p in procs), "a migrate process exited before taking the lock"
            time.sleep(0.1)
    # A hang guard, not a speed bound: the process that takes the lock first migrates the whole chain, which took
    # over 60 s on a loaded release runner (v0.65.1).
    finish_by = time.monotonic() + 200
    for p in procs:
        p.wait(timeout=max(1.0, finish_by - time.monotonic()))
    outputs = [(out.read_text(encoding="utf-8"), err.read_text(encoding="utf-8")) for out, err in streams]
    assert [p.returncode for p in procs] == [0, 0], [err for _, err in outputs]

    logs = [pg.log_lines(err) for _, err in outputs]
    upgrades = [line for lines in logs for line in lines if line["msg"].startswith("Running upgrade")]
    # one line per revision of the hub's chain and of the installed core plugins', all from the process that took the
    # lock first
    assert len(upgrades) == len(ALL) + pg.plugin_revision_count()
    outcomes = [outcome(lines) for lines in logs]
    assert sorted(line.get("applied", []) for line in outcomes) == [[], list(ALL)]
    assert all(any(line["msg"].startswith("waiting for the migration lock") for line in lines) for lines in logs)
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [(HEAD,)]
    assert tables(hub_db) == TABLES | {"alembic_version"} | pg.plugin_chain_tables()


def test_a_database_at_an_unknown_revision_is_refused(hub_db):
    move_to(hub_db, "head")
    query(hub_db, update(ALEMBIC_VERSION).values(version_num="9999").returning(ALEMBIC_VERSION.c.version_num))
    before = query(hub_db, SNAPSHOT)
    with pytest.raises(
        MigrationError, match=rf"revision 9999, which evo-agents .* does not know \(its newest is {HEAD}\)"
    ):
        migrate(hub_db.dsn)
    run = pg.cli(["hub", "migrate", "--dsn", hub_db.dsn], env=pg.clean_env())
    assert run.returncode == 1
    (error,) = [line for line in pg.log_lines(run.stderr) if line["level"] == "error"]
    assert "9999" in error["msg"] and hub_db.password not in run.stderr
    assert query(hub_db, SNAPSHOT) == before


@pytest.mark.wall_clock
def test_waiting_for_the_lock_is_bounded(hub_db):
    with live.connect(hub_db) as holder:
        holder.execute(select(func.pg_advisory_lock(LOCK_KEY)))
        started = time.monotonic()
        with pytest.raises(MigrationError, match="held the migration lock for more than 1s"):
            migrate(hub_db.dsn, lock_timeout=1)
        assert time.monotonic() - started < 15
    assert "alembic_version" not in tables(hub_db)


def test_an_unreachable_database_fails_the_command_without_its_password():
    dsn = f"postgresql://hub:Unreachable-Secret-7@127.0.0.1:{pg.free_port()}/hub"
    run = pg.cli(["hub", "migrate"], env=pg.clean_env(EVO_HUB_DSN=dsn))
    assert run.returncode == 1
    (error,) = [line for line in pg.log_lines(run.stderr) if line["level"] == "error"]
    assert error["msg"].startswith("migration failed: OperationalError")
    assert error["db"].startswith("postgresql://hub:***@127.0.0.1:")
    assert "Unreachable-Secret-7" not in run.stderr


def test_revisions_form_one_chain_of_numbered_files():
    script = ScriptDirectory.from_config(alembic_config())
    chain = list(reversed(list(script.walk_revisions())))
    assert script.get_heads() == [head_revision()]
    assert tuple(rev.revision for rev in chain) == ALL
    previous = None
    for number, rev in enumerate(chain, start=1):
        assert rev.revision == f"{number:04d}"
        assert re.fullmatch(rf"{rev.revision}_[a-z0-9_]+\.py", Path(rev.path).name)
        assert rev.down_revision == previous
        previous = rev.revision


def move_to(db, revision: str, *, down: bool = False) -> None:
    """Upgrade the database to ``revision`` with Alembic, every revision in one transaction, as ``migrate`` drives it,
    or downgrade it, each revision committed on its own (``pg.migrate_in_steps``): a test going down from the head
    holds a lock on each table, index and sequence the whole chain touches until it commits, and with the other xdist
    workers on the server that ran Postgres out of shared memory (max_locks_per_transaction) at v0.77.3. An empty
    database first becomes a copy of the nearest template at or below ``revision`` (``pg.template_below``), which the
    pytest process migrated once: from nothing, every test would migrate again the chain below the revision it
    tests."""
    if not down and query(db, select(func.to_regclass("public.alembic_version")))[0][0] is None:
        if below := pg.template_below(revision):
            pg.copy_into(db, below[1])
    pg.move(db, revision, down=down, in_steps=down)


def columns(db, name: str) -> set[str]:
    columns = INFO_COLUMNS.c
    named = select(columns.column_name).where(columns.table_schema == "public", columns.table_name == name)
    return {row[0] for row in query(db, named)}


def test_0002_adds_the_harness_paths_to_a_database_holding_projects(hub_db):
    move_to(hub_db, "0001")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(insert(hub_tables.project_repos).values(project_id=ids["project"], name="app"))
    move_to(hub_db, "0002")
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [("0002",)]
    assert {"cluster", "workspace", "harness_path"} <= columns(hub_db, "projects")
    assert "path" in columns(hub_db, "project_repos")
    # Projects registered before 0002 keep their rows, without paths, which `hub registry pull` skips.
    projects, repos = hub_tables.projects.c, hub_tables.project_repos.c
    paths = select(projects.name, projects.cluster, projects.workspace, projects.harness_path)
    assert query(hub_db, paths) == [("demo", None, None, None)]
    assert query(hub_db, select(repos.name, repos.path)) == [("app", None)]

    move_to(hub_db, "0001", down=True)
    assert not {"cluster", "workspace", "harness_path"} & columns(hub_db, "projects")
    assert query(hub_db, select(projects.name)) == [("demo",)]
    assert query(hub_db, select(repos.name)) == [("app",)]

    # From 0001 with rows in it, migrate runs 0002 and every later revision, and says so.
    result = migrate(hub_db.dsn)
    assert (result.before, result.applied, result.after) == (("0001",), ALL[ALL.index("0002") :], (HEAD,))


def build(project_id: int, artifact_sha256: str, content_hash: str):
    """A succeeded build of ``project_id`` as revision 0007 knows it, returning its id."""
    builds = hub_tables.kg_builds
    return (
        insert(builds)
        .values(
            project_id=project_id,
            status="succeeded",
            artifact_sha256=artifact_sha256,
            artifact_size=10,
            content_hash=content_hash,
            nodes=1,
            edges=0,
            started_at=func.now(),
            finished_at=func.now(),
        )
        .returning(builds.c.id)
    )


def test_0008_keeps_the_builds_and_going_back_fails_the_pruned_ones(hub_db):
    move_to(hub_db, "0007")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        first = one(conn, build(ids["project"], "a" * 64, "sha256:" + "c" * 64))
        second = one(conn, build(ids["project"], "b" * 64, "sha256:" + "c" * 64))
    move_to(hub_db, "0008")
    assert {"artifact_reused_from", "artifact_pruned_at"} <= columns(hub_db, "kg_builds")
    builds, deletions = hub_tables.kg_builds, hub_tables.blob_deletions
    with live.connect(hub_db) as conn:
        conn.execute(update(builds).values(artifact_reused_from=first).where(builds.c.id == second))
        conn.execute(
            update(builds).values(artifact_sha256=None, artifact_pruned_at=func.now()).where(builds.c.id == first)
        )
        for bad in (
            update(builds)
            .values(artifact_pruned_at=None)
            .where(builds.c.id == first),  # succeeded without any artifact
            update(builds).values(artifact_pruned_at=func.now()).where(builds.c.id == second),  # pruned yet holding one
            update(builds).values(artifact_reused_from=builds.c.id).where(builds.c.id == second),
            insert(deletions).values(sha256="not-a-hash", size=1, kind="kg-graph"),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
        conn.execute(insert(deletions).values(sha256="a" * 64, size=10, kind="kg-graph"))

    move_to(hub_db, "0007", down=True)
    assert "blob_deletions" not in tables(hub_db)
    kept = select(builds.c.id, builds.c.status, builds.c.artifact_sha256, builds.c.error.is_not(None))
    assert query(hub_db, kept.order_by(builds.c.id)) == [
        (first, "failed", None, True),
        (second, "succeeded", "b" * 64, False),
    ]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0008") :]


def _worker_row(ids, token_id: int, name: str, slots: int, **values):
    """The INSERT of a worker of the seeded user with ``slots``, returning its id."""
    host = {"hostname": "mac", "os": "darwin", "arch": "arm64", "agent_version": "0.13.0"}
    workers = hub_tables.workers
    row = {"owner_id": ids["user"], "token_id": token_id, "name": name, "slots": slots, **host, **values}
    return insert(workers).values(row).returning(workers.c.id)


def _pairing_row(ids, selector: str, slots: int, made_ago: timedelta):
    """The INSERT of an unused pairing of the seeded user for demo with ``slots``, made ``made_ago`` and lasting ten
    minutes, returning its id."""
    pairings = hub_tables.worker_pairings
    row = {"code_selector": selector, "code_hash": "2" * 64, "owner_id": ids["user"], "name": "paired"}
    made = func.now() - made_ago
    row |= {
        "projects": [ids["project"]],
        "slots": slots,
        "created_at": made,
        "expires_at": made + timedelta(minutes=10),
    }
    return insert(pairings).values(row).returning(pairings.c.id)


def test_0026_takes_up_to_sixteen_slots_and_going_back_refuses_a_live_worker_over_eight(hub_db):
    move_to(hub_db, "0025")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = hub_tables.tokens.c.id
        tokens = [
            one(conn, _token(ids, kind="worker", token_hash=f"{n}" * 64, host="mac").returning(token_id))
            for n in range(3)
        ]
        with pytest.raises(errors.CheckViolation):  # eight at most before 0026
            conn.execute(_worker_row(ids, tokens[0], "big", 9))
    move_to(hub_db, "0026")
    workers, pairings = hub_tables.workers, hub_tables.worker_pairings
    with live.connect(hub_db) as conn:
        live_id = one(conn, _worker_row(ids, tokens[0], "big", 16, free_slots=16))
        gone_id = one(conn, _worker_row(ids, tokens[1], "gone", 12, free_slots=12, revoked_at=func.now()))
        small_id = one(conn, _worker_row(ids, tokens[2], "small", 2, free_slots=2))
        waiting_id = one(conn, _pairing_row(ids, "WXYZ", 16, timedelta(minutes=1)))
        expired_id = one(conn, _pairing_row(ids, "ABCD", 9, timedelta(minutes=20)))
        for bad in (
            update(workers).values(slots=17).where(workers.c.id == small_id),
            update(workers).values(slots=0).where(workers.c.id == small_id),
            update(workers).values(free_slots=17).where(workers.c.id == small_id),
            update(pairings).values(slots=17).where(pairings.c.id == waiting_id),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)

    # Going back refuses, naming them, while a live worker or a live pairing holds more than eight; nothing changed.
    with pytest.raises(RuntimeError, match=rf"worker {live_id}, pairing {waiting_id} have more"):
        move_to(hub_db, "0025", down=True)
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [("0026",)]
    live.sql(hub_db, update(workers).values(slots=8).where(workers.c.id == live_id))
    with pytest.raises(RuntimeError, match=rf"pairing {waiting_id} has more"):
        move_to(hub_db, "0025", down=True)
    live.sql(hub_db, update(pairings).values(expires_at=func.now()).where(pairings.c.id == waiting_id))

    # Then it goes back: the revoked worker and the used or expired pairings keep eight, free_slots at most eight.
    move_to(hub_db, "0025", down=True)
    kept = select(workers.c.id, workers.c.slots, workers.c.free_slots).order_by(workers.c.id)
    assert query(hub_db, kept) == [(live_id, 8, 8), (gone_id, 8, 8), (small_id, 2, 2)]
    assert query(hub_db, select(pairings.c.id, pairings.c.slots).order_by(pairings.c.id)) == [
        (waiting_id, 8),
        (expired_id, 8),
    ]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(workers).values(slots=9).where(workers.c.id == small_id))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0026") :]


def _author_run(ids, **extra):
    """The INSERT of a queued author run of the seeded user in demo, on no plan, with ``extra``, returning its id."""
    runs = hub_tables.runs
    row = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "author", "request": "A wait helper."}
    row |= {"requested_runtime": "claude-code", "runtime": "claude-code", "mode": "headless", "approval": "auto"}
    row |= {"timeout_s": 3600, "state": "queued", "repos": [{"repo": "harness", "branch": "main"}]} | extra
    return insert(runs).values(row).returning(runs.c.id)


def _decision_row(ids, run_id: int, plan_id: str | None):
    """The INSERT of an open decision of ``run_id`` on ``plan_id``, returning its id."""
    decisions = hub_tables.decisions
    options = [{"key": "a", "label": "A"}, {"key": "b", "label": "B"}]
    row = {"run_id": run_id, "project_id": ids["project"], "plan_id": plan_id, "category": "scope"}
    row |= {"question": "Which one?", "options": options}
    return insert(decisions).values(row).returning(decisions.c.id)


def test_0029_lets_an_author_decision_have_no_plan_and_going_back_deletes_those_with_their_inbox_rows(hub_db):
    move_to(hub_db, "0028")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        with pytest.raises(errors.NotNullViolation):  # every decision had a plan before 0029
            conn.execute(_decision_row(ids, run_id, None))
    move_to(hub_db, "0029")
    t = hub_tables
    with live.connect(hub_db) as conn:
        planless = one(conn, _decision_row(ids, run_id, None))
        planned = one(conn, _decision_row(ids, run_id, "wait-helper"))
        for decision_id in (planless, planned):
            conn.execute(
                insert(t.run_inbox).values(run_id=run_id, sent_by=ids["user"], body="A.", decision_id=decision_id)
            )
            notice = {"user_id": ids["user"], "kind": "decision", "project_id": ids["project"], "title": "Asks"}
            conn.execute(insert(t.notifications).values(**notice, run_id=run_id, decision_id=decision_id))

    # Going back deletes the decision without a plan, the answer in the inbox and the notification naming it.
    move_to(hub_db, "0028", down=True)
    assert query(hub_db, select(t.decisions.c.id, t.decisions.c.plan_id)) == [(planned, "wait-helper")]
    assert query(hub_db, select(t.run_inbox.c.decision_id)) == [(planned,)]
    assert query(hub_db, select(t.notifications.c.decision_id)) == [(planned,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.NotNullViolation):
        conn.execute(_decision_row(ids, run_id, None))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0029") :]


def _chat_run(ids, chat_id: int, message_id: int | None, **extra):
    """The INSERT of a queued chat run of the seeded user in demo, started by ``message_id`` of ``chat_id``."""
    runs = hub_tables.runs
    row = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "chat", "branch": "chat/1"}
    row |= {"requested_runtime": "claude-code", "runtime": "claude-code", "mode": "headless", "approval": "auto"}
    row |= {"timeout_s": 3600, "state": "queued", "chat_id": chat_id, "chat_message_id": message_id, "hop": 1}
    return insert(runs).values(row | extra).returning(runs.c.id)


CHATS_0032 = table("chats", column("id"), column("budget_usd"))  # the chat's budget, from 0032 until 0072


def test_0032_takes_chat_runs_of_a_chat_message_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0031")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        chat_id = one(
            conn, insert(t.chats).values(title="Release talk", created_by=ids["user"]).returning(t.chats.c.id)
        )
        message = insert(t.chat_messages).values(chat_id=chat_id, seq=1, body="@reviewer look", label=[])
        message_id = one(conn, message.returning(t.chat_messages.c.id))
        runs = t.runs
        no_chat_kind = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "chat", "timeout_s": 3600}
        no_chat_kind |= {"requested_runtime": "any", "runtime": "any", "mode": "headless", "approval": "auto"}
        with pytest.raises(errors.CheckViolation):  # no chat run before 0032
            conn.execute(insert(runs).values(no_chat_kind))
    move_to(hub_db, "0032")
    with live.connect(hub_db) as conn:
        first = one(conn, _chat_run(ids, chat_id, message_id))
        resumed = one(conn, _chat_run(ids, chat_id, message_id, resume_of_run_id=first, hop=2))
        one(conn, _chat_run(ids, chat_id, message_id, attempt=2, parent_run_id=resumed, repos=null()))
        author = one(conn, _author_run(ids))
        for bad in (
            _chat_run(ids, chat_id, None),
            _chat_run(ids, chat_id, message_id, hop=4),
            _chat_run(ids, chat_id, message_id, hop=None),
            insert(runs).values(
                project_id=ids["project"],
                dispatched_by=ids["user"],
                kind="chat",
                timeout_s=3600,
                requested_runtime="any",
                runtime="any",
                mode="headless",
                approval="auto",
            ),
            update(runs).values(chat_id=chat_id, chat_message_id=message_id, hop=1).where(runs.c.id == author),
            update(CHATS_0032).values(budget_usd=0).where(CHATS_0032.c.id == chat_id),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
    assert query(hub_db, select(CHATS_0032.c.budget_usd)) == [(5.0,)]

    # Going back deletes the chat runs, the one going on in another's session and the retry included; the rest stays.
    move_to(hub_db, "0031", down=True)
    assert query(hub_db, select(t.runs.c.id, t.runs.c.kind).order_by(t.runs.c.id)) == [(author, "author")]
    assert query(hub_db, select(t.chat_messages.c.id)) == [(message_id,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0032") :]


def _local_run(ids, session_id: str, **extra):
    """The INSERT of a running local run of the seeded user in demo, returning its id."""
    runs = hub_tables.runs
    row = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "local", "session_id": session_id}
    row |= {"requested_runtime": "claude-code", "runtime": "claude-code", "mode": "interactive", "approval": "auto"}
    row |= {"timeout_s": 86400, "state": "running", "machine": "mac", "cwd": "/work", "claude_email": "me@example.com"}
    row |= {"last_activity_at": func.now()} | extra
    return insert(runs).values(row).returning(runs.c.id)


def test_0033_takes_local_runs_once_per_session_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0032")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        author = one(conn, _author_run(ids))
        with pytest.raises(errors.CheckViolation):  # no local run before 0033
            old = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "local", "session_id": "s0"}
            old |= {"requested_runtime": "claude-code", "runtime": "claude-code", "mode": "interactive"}
            old |= {"approval": "auto", "timeout_s": 86400, "state": "running"}
            conn.execute(insert(table("runs", *(column(name) for name in old))).values(old))
    move_to(hub_db, "0033")
    with live.connect(hub_db) as conn:
        one(conn, _local_run(ids, "s1"))
        for state in ("waiting", "idle", "ended"):
            extra = {"state": state}
            if state == "waiting":
                extra["waiting_since"] = func.now()
            if state == "ended":
                extra["finished_at"] = func.now()
            one(conn, _local_run(ids, f"s-{state}", **extra))
        for bad in (
            _local_run(ids, "s1"),  # one run per session
            _local_run(ids, "b1", machine=None),
            _local_run(ids, "b2", cwd=""),
            _local_run(ids, "b3", claude_email="a\nb"),
            _local_run(ids, "b4", state="queued"),
            _local_run(ids, "b5", last_activity_at=None),
            update(t.runs).values(state="idle").where(t.runs.c.id == author),
            update(t.runs).values(machine="mac").where(t.runs.c.id == author),
        ):
            with pytest.raises(
                errors.CheckViolation if bad.is_update else (errors.CheckViolation, errors.UniqueViolation)
            ):
                conn.execute(bad)
    move_to(hub_db, "0032", down=True)
    assert query(hub_db, select(t.runs.c.id, t.runs.c.kind).order_by(t.runs.c.id)) == [(author, "author")]
    assert "machine" not in columns(hub_db, "runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0033") :]


def _plugin_version(plugin_id: int, user_id: int, **extra):
    """The INSERT of version 1.0.0 of plugin ``plugin_id``, signed with an Ed25519 key."""
    row = {"plugin_id": plugin_id, "version": "1.0.0", "sha256": "b" * 64, "size": 10, "r2_key": "blobs/sha256/b"}
    row |= {"publisher": "acme", "tier": "isolated", "manifest": {"id": "sandbox"}, "signature": {"kind": "ed25519"}}
    row |= {"signature_kind": "ed25519", "signed_by": "ed25519:0123", "published_by": user_id}
    return insert(hub_tables.plugin_versions).values(row | extra)


def test_0034_keeps_the_plugin_store_and_going_back_drops_it_with_the_hubs_plugin_bundles(hub_db):
    move_to(hub_db, "0033")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        bundle = {"project_id": None, "sha256": "b" * 64, "size": 10, "kind": "plugin-bundle"}
        with pytest.raises(errors.CheckViolation):  # the hub held only skill bundles itself before 0034
            conn.execute(insert(t.blobs).values(bundle))
    move_to(hub_db, "0034")
    plugins = t.plugins
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.blobs).values(bundle))
        plugin_id = one(conn, insert(plugins).values(name="sandbox", publisher="acme").returning(plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        installed = {"installed_version": "1.0.0", "installed_by": ids["user"], "installed_at": func.now()}
        conn.execute(update(plugins).values(installed).where(plugins.c.id == plugin_id))
        notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "plugin_disabled", "title": "Off"}
        conn.execute(insert(t.notifications).values(notice))
        for bad in (
            insert(plugins).values(name="Bad_Name", publisher="acme"),
            update(plugins).values(installed_version="9.9.9").where(plugins.c.id == plugin_id),
            update(plugins).values(installed_by=None).where(plugins.c.id == plugin_id),
            update(plugins).values(disabled_reason="old").where(plugins.c.id == plugin_id),
            _plugin_version(plugin_id, ids["user"], version="2.0.0", tier="trusted"),
            _plugin_version(plugin_id, ids["user"], version="2.0.0", signature_kind="gpg"),
            _plugin_version(plugin_id, ids["user"], version="2.0.0", sha256="B" * 64),
        ):
            with pytest.raises((errors.CheckViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)

    # Going back drops the store, the hub's plugin bundles and the notices that a plugin was turned off.
    move_to(hub_db, "0033", down=True)
    assert "plugins" not in tables(hub_db) and "plugin_versions" not in tables(hub_db)
    assert query(hub_db, select(t.blobs.c.sha256).where(t.blobs.c.project_id.is_(None))) == []
    assert query(hub_db, select(t.notifications.c.id)) == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0034") :]


def test_0035_places_plugins_in_projects_and_going_back_drops_the_grants_configs_and_run_records(hub_db):
    move_to(hub_db, "0034")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugins = t.plugins
        plugin_id = one(conn, insert(plugins).values(name="sandbox", publisher="acme").returning(plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        profile = {"project_id": ids["project"], "handle": "helper", "name": "Helper", "color": "#336699"}
        profile |= {"permissions": {}, "created_by": ids["user"]}
        profile_id = one(conn, insert(t.agent_profiles).values(profile).returning(t.agent_profiles.c.id))
        run_id = one(conn, _author_run(ids))
    move_to(hub_db, "0035")
    configs, runs = t.plugin_configs, t.runs
    by = {"changed_by": ids["user"], "plugin_id": plugin_id}
    with live.connect(hub_db) as conn:
        enabled = {"project_id": ids["project"], "plugin_id": plugin_id, "permissions": ["runs:read"]}
        conn.execute(insert(t.project_plugins).values(enabled | {"enabled_by": ids["user"], "granted_by": ids["user"]}))
        conn.execute(insert(configs).values(by | {"layer": "instance", "version": 1, "values": {"greeting": "hi"}}))
        conn.execute(insert(configs).values(by | {"layer": "instance", "version": 2, "rolled_back_to": 1}))
        conn.execute(insert(configs).values(by | {"layer": "project", "project_id": ids["project"], "version": 1}))
        agent = {"layer": "agent", "project_id": ids["project"], "profile_id": profile_id, "version": 1}
        conn.execute(insert(configs).values(by | agent))
        conn.execute(update(runs).values(plugin_config={"sandbox": {"greeting": "run"}}).where(runs.c.id == run_id))
        record = {"run_id": run_id, "plugin_id": plugin_id, "version": "1.0.0", "config_digest": "sha256:" + "a" * 64}
        conn.execute(insert(t.run_plugins).values(record))
        for bad in (
            insert(t.project_plugins).values(enabled | {"permissions": ["root:all"], "enabled_by": 1, "granted_by": 1}),
            insert(configs).values(by | {"layer": "instance", "version": 1}),  # one version 1 per layer
            insert(configs).values(by | {"layer": "instance", "project_id": ids["project"], "version": 3}),
            insert(configs).values(by | {"layer": "agent", "project_id": ids["project"], "version": 2}),
            insert(configs).values(by | {"layer": "hub", "version": 1}),
            insert(configs).values(by | {"layer": "instance", "version": 3, "rolled_back_to": 3}),
            insert(configs).values(by | {"layer": "instance", "version": 3, "values": [1]}),
            update(runs).values(plugin_config=[1]).where(runs.c.id == run_id),
            insert(t.run_plugins).values(record | {"version": "9.9.9"}),
            update(t.run_plugins).values(config_digest="md5:00"),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)

    # Going back drops the grants, the config versions, the run's own layer and the run records; the run stays.
    move_to(hub_db, "0034", down=True)
    gone = {"project_plugins", "plugin_configs", "run_plugins"}
    assert not gone & tables(hub_db)
    assert query(hub_db, select(t.runs.c.id)) == [(run_id,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0035") :]


def test_0036_keeps_plugin_tokens_and_backends_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0035")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="sandbox", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
    move_to(hub_db, "0036")
    backend = {"plugin_id": plugin_id, "version": "1.0.0", "state": "running", "isolation": "uid", "pid": 42}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.plugin_tokens).values(plugin_id=plugin_id, token_hash="a" * 64))
        conn.execute(insert(t.plugin_backends).values(backend))
        for bad in (
            insert(t.plugin_tokens).values(plugin_id=plugin_id, token_hash="a" * 64),  # one row per token
            insert(t.plugin_tokens).values(plugin_id=plugin_id, token_hash="evp_plaintext"),
            insert(t.plugin_tokens).values(plugin_id=plugin_id + 1, token_hash="b" * 64),
            update(t.plugin_backends).values(state="crashed"),
            update(t.plugin_backends).values(isolation="none"),
            update(t.plugin_backends).values(restarts=-1),
            update(t.plugin_backends).values(error="x" * 4001),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)
        conn.execute(delete(t.plugins).where(t.plugins.c.id == plugin_id))  # removing a plugin takes its rows
        assert one(conn, select(func.count()).select_from(t.plugin_tokens)) == 0
        assert one(conn, select(func.count()).select_from(t.plugin_backends)) == 0

    move_to(hub_db, "0035", down=True)
    assert not {"plugin_tokens", "plugin_backends"} & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0036") :]


def test_0037_keeps_the_versions_of_branding_and_feature_toggles_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0036")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0037")
    row = {"kind": "features", "project_id": ids["project"], "version": 1, "values": {"kg": False}}
    row["changed_by"] = ids["user"]
    image = {"project_id": None, "size": 10, "created_by": ids["user"]}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.hub_settings).values(row))
        conn.execute(insert(t.hub_settings).values({**row, "kind": "branding", "project_id": None, "values": {}}))
        conn.execute(insert(t.blobs).values({**image, "sha256": "c" * 64, "kind": "branding-image"}))
        for bad in (
            insert(t.hub_settings).values(row),  # one row per version of a layer
            insert(t.hub_settings).values({**row, "kind": "theme", "version": 2}),
            insert(t.hub_settings).values({**row, "kind": "branding"}),  # the hub's alone, never a project's
            insert(t.hub_settings).values({**row, "version": 0}),
            insert(t.hub_settings).values({**row, "version": 2, "rolled_back_to": 2}),
            insert(t.hub_settings).values({**row, "version": 2, "values": [1]}),
            insert(t.blobs).values({**image, "sha256": "d" * 64, "kind": "agent-avatar"}),  # a project's kind
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)

    move_to(hub_db, "0036", down=True)
    assert "hub_settings" not in tables(hub_db)
    assert query(hub_db, select(t.blobs.c.sha256).where(t.blobs.c.kind == "branding-image")) == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0037") :]


def test_0038_keeps_plugin_deliveries_and_image_plugins_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0037")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="sandbox", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        image = {"signature_kind": "image", "signed_by": "image:pkg:MANIFEST", "published_by": None}
        with pytest.raises((errors.CheckViolation, errors.NotNullViolation)):  # a version had a publisher before 0038
            conn.execute(_plugin_version(plugin_id, ids["user"], version="2.0.0", **image))
    move_to(hub_db, "0038")
    core = {"name": "notes", "publisher": "evo-agents"}
    delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "kind": "run.state", "contribution": "runs"}
    delivery["payload"] = {"run_id": 1}
    with live.connect(hub_db) as conn:
        core_id = one(conn, insert(t.plugins).values(core).returning(t.plugins.c.id))
        conn.execute(_plugin_version(core_id, ids["user"], tier="core", **image))
        installed = {"installed_version": "1.0.0", "installed_by": None, "installed_at": func.now()}  # by nobody
        conn.execute(update(t.plugins).values(installed).where(t.plugins.c.id == core_id))
        conn.execute(insert(t.plugin_deliveries).values(delivery))
        for bad in (
            _plugin_version(plugin_id, ids["user"], version="2.0.0", published_by=None),  # signed, by nobody
            _plugin_version(plugin_id, ids["user"], version="2.0.0", signature_kind="image"),  # an image's, by someone
            update(t.plugins).values(installed_at=None).where(t.plugins.c.id == core_id),
            insert(t.plugin_deliveries).values({**delivery, "kind": "run.started"}),
            insert(t.plugin_deliveries).values({**delivery, "contribution": "Runs!"}),
            insert(t.plugin_deliveries).values({**delivery, "state": "lost"}),
            insert(t.plugin_deliveries).values({**delivery, "state": "delivered"}),  # without its time
            insert(t.plugin_deliveries).values({**delivery, "attempts": -1}),
            insert(t.plugin_deliveries).values({**delivery, "last_error": "x" * 2001}),
        ):
            with pytest.raises((errors.CheckViolation, errors.NotNullViolation)):
                conn.execute(bad)

    move_to(hub_db, "0037", down=True)
    assert "plugin_deliveries" not in tables(hub_db)
    assert query(hub_db, select(t.plugins.c.name)) == [("sandbox",)]  # the image's plugin went with its versions
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0038") :]


def test_0039_takes_runs_of_plugins_runtimes_and_the_plugins_of_a_worker_and_going_back_deletes_those_runs(hub_db):
    move_to(hub_db, "0038")
    t = hub_tables
    plugin = {"requested_runtime": "sandbox/fake", "runtime": "sandbox/fake"}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        core = one(conn, _author_run(ids))
        token = one(conn, _token(ids, kind="worker", token_hash="7" * 64, host="mac").returning(t.tokens.c.id))
        with pytest.raises(errors.CheckViolation):  # the core's runtimes alone before 0039
            conn.execute(_author_run(ids, **plugin))
    move_to(hub_db, "0039")
    with live.connect(hub_db) as conn:
        first = one(conn, _author_run(ids, **plugin))
        retry = one(conn, _author_run(ids, **plugin, attempt=2, parent_run_id=first))
        worker = one(conn, _worker_row(ids, token, "mac", 1))
        assert query(hub_db, select(t.workers.c.plugins).where(t.workers.c.id == worker)) == [([],)]
        conn.execute(update(t.workers).values(plugins=["sandbox", "srs-docs"]).where(t.workers.c.id == worker))
        for bad in (
            _author_run(ids, requested_runtime="Sandbox/fake", runtime="Sandbox/fake"),
            _author_run(ids, requested_runtime="sandbox/fake/x", runtime="sandbox/fake/x"),
            update(t.workers).values(plugins=["Sandbox"]).where(t.workers.c.id == worker),
            update(t.workers).values(plugins=['sandbox","x']).where(t.workers.c.id == worker),
            update(t.workers).values(plugins=[f"p{n}" for n in range(17)]).where(t.workers.c.id == worker),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
    assert retry > first
    move_to(hub_db, "0038", down=True)
    assert query(hub_db, select(t.runs.c.id)) == [(core,)], "the runs of the plugin's runtime went, retries first"
    assert "plugins" not in columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0039") :]


def _profile_row(ids, handle: str, permissions: dict, *, default: bool = False):
    """The INSERT of an agent profile of demo, the default one with ``default``, returning its id."""
    ap = hub_tables.agent_profiles
    row = {"project_id": ids["project"], "handle": handle, "name": handle, "color": "#475569"}
    row |= {"is_default": default, "permissions": permissions, "created_by": ids["user"]}
    return insert(ap).values(row).returning(ap.c.id)


def test_0040_gives_every_profile_the_environment_axis_and_runs_their_environment_and_going_back_takes_them(hub_db):
    move_to(hub_db, "0039")
    t, ap = hub_tables, hub_tables.agent_profiles
    seven = {axis: {"mode": "all"} for axis in ("credential", "tool", "skill", "worker", "project", "model", "runtime")}
    eight = {**seven, "environment": {"mode": "all"}}
    limited = {**seven, "tool": {"mode": "allowlist", "allow": ["read"]}}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        default = one(conn, _profile_row(ids, "demo", seven, default=True))
        reader = one(conn, _profile_row(ids, "reader", limited))
        with pytest.raises(errors.CheckViolation):  # a default profile's seven axes, all, before 0040
            conn.execute(update(ap).values(permissions=eight).where(ap.c.id == default))
    move_to(hub_db, "0040")
    held = dict(query(hub_db, select(ap.c.id, ap.c.permissions)))
    assert held == {default: eight, reader: {**limited, "environment": {"mode": "all"}}}
    boxed = {**eight, "environment": {"mode": "allowlist", "allow": ["sandbox/box", "host"]}}
    with live.connect(hub_db) as conn:
        conn.execute(update(ap).values(permissions=boxed).where(ap.c.id == reader))
        for bad in (
            update(ap).values(permissions=seven).where(ap.c.id == default),  # the eight axes, all, now
            update(ap).values(permissions=boxed).where(ap.c.id == default),
            _author_run(ids, environment="host"),  # NULL is the host
            _author_run(ids, environment="Sandbox/box"),
            _author_run(ids, environment="sandbox/box/x"),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
        boxed_run = one(conn, _author_run(ids, environment="sandbox/box"))
        host_run = one(conn, _author_run(ids))
    on = dict(query(hub_db, select(t.runs.c.id, t.runs.c.environment)))
    assert on == {boxed_run: "sandbox/box", host_run: None}
    move_to(hub_db, "0039", down=True)
    assert "environment" not in columns(hub_db, "runs")
    held = dict(query(hub_db, select(ap.c.id, ap.c.permissions)))
    assert held == {default: seven, reader: seven}, "the axis went, its allowlist with it"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0040") :]


def test_0041_gives_every_profile_an_empty_list_of_agent_packs_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0040")
    ap = hub_tables.agent_profiles
    axes = ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
    eight = {axis: {"mode": "all"} for axis in axes}
    pack = {"plugin": "sandbox", "name": "review", "version": "1.0.0"}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        default = one(conn, _profile_row(ids, "demo", eight, default=True))
        reader = one(conn, _profile_row(ids, "reader", {**eight, "tool": {"mode": "allowlist", "allow": ["read"]}}))
    move_to(hub_db, "0041")
    assert dict(query(hub_db, select(ap.c.id, ap.c.packs))) == {default: [], reader: []}
    with live.connect(hub_db) as conn:
        conn.execute(update(ap).values(packs=[pack]).where(ap.c.id == reader))
        for bad in (
            update(ap).values(packs=[pack]).where(ap.c.id == default),  # a default profile attaches none
            update(ap).values(packs={"plugin": "sandbox"}).where(ap.c.id == reader),  # a list only
            update(ap).values(packs=[pack] * 17).where(ap.c.id == reader),  # at most 16
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
    assert dict(query(hub_db, select(ap.c.id, ap.c.packs))) == {default: [], reader: [pack]}
    move_to(hub_db, "0040", down=True)
    assert "packs" not in columns(hub_db, "agent_profiles")
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # the check of schema 0040 is back
            conn.execute(update(ap).values(instructions="be brief").where(ap.c.id == default))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0041") :]


def _task_run(ids, agent_type_id: int | None, **extra):
    """The INSERT of a queued task run of the seeded user in demo for agent type ``agent_type_id``."""
    runs = hub_tables.runs
    row = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "task", "request": "Fix the wait."}
    row |= {"requested_runtime": "any", "runtime": "any", "mode": "headless", "approval": "auto", "timeout_s": 3600}
    row |= {"state": "queued", "branch": "task/1", "agent_type_id": agent_type_id, "pulls": []}
    return insert(runs).values(row | extra).returning(runs.c.id)


def test_0042_takes_agent_types_and_task_runs_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0041")
    t = hub_tables
    eight = {
        axis: {"mode": "all"}
        for axis in ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
    }
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="sandbox", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        profile_id = one(conn, _profile_row(ids, "triager", eight))
        author = one(conn, _author_run(ids))
        delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "kind": "task.result", "contribution": "runs"}
        delivery["payload"] = {"task_id": 1}
        with pytest.raises(errors.CheckViolation):  # no event task.result before 0042
            conn.execute(insert(t.plugin_deliveries).values(delivery))
    move_to(hub_db, "0042")
    agent_types = t.project_agent_types
    row = {"project_id": ids["project"], "plugin_id": plugin_id, "name": "triage", "profile_id": profile_id}
    row |= {"run_as": ids["user"], "daily_usd": 5.0, "enabled_by": ids["user"]}
    pull = {"repo": "app", "url": "https://github.com/acme/app/pull/1", "number": 1}
    with live.connect(hub_db) as conn:
        type_id = one(conn, insert(agent_types).values(row).returning(agent_types.c.id))
        first = one(conn, _task_run(ids, type_id))
        one(conn, _task_run(ids, type_id, attempt=2, parent_run_id=first, pulls=[pull], repos=null()))
        conn.execute(insert(t.plugin_deliveries).values(delivery))
        conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": "run.state"}))
        for bad in (
            _task_run(ids, None),  # a task run names its agent type
            _task_run(ids, type_id, request=None),  # and its task
            _author_run(ids, agent_type_id=type_id),  # and only a task run names one
            _task_run(ids, type_id, pulls={"repo": "app"}),  # a list of pull requests only
            _task_run(ids, type_id, pulls=[pull] * 51),  # at most 50
            insert(agent_types).values({**row, "name": "other", "daily_usd": 0}),
            insert(agent_types).values({**row, "name": "other", "daily_usd": 1000.5}),
            insert(agent_types).values({**row, "name": "Other"}),
            insert(  # agent_types no longer has the column: 0194 drops it
                table(
                    "project_agent_types",
                    *(column(n) for n in ("project_id", "plugin_id", "name", "profile_id", "run_as", "daily_usd")),
                    column("enabled_by"),
                    column("workers"),
                )
            ).values(
                project_id=ids["project"],
                plugin_id=plugin_id,
                name="other",
                profile_id=profile_id,
                run_as=ids["user"],
                daily_usd=5,
                enabled_by=ids["user"],
                workers=[f"w{n}" for n in range(17)],
            ),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
        with pytest.raises(errors.UniqueViolation):  # a project enables a type once
            conn.execute(insert(agent_types).values(row))
    assert query(hub_db, select(t.runs.c.kind).order_by(t.runs.c.id)) == [("author",), ("task",), ("task",)]

    # Going back deletes the task runs, the retry included, and the deliveries of task.result; the rest stays.
    move_to(hub_db, "0041", down=True)
    assert "project_agent_types" not in tables(hub_db)
    assert not {"agent_type_id", "pulls"} & columns(hub_db, "runs")
    assert query(hub_db, select(t.runs.c.id, t.runs.c.kind)) == [(author, "author")]
    assert query(hub_db, select(t.plugin_deliveries.c.kind)) == [("run.state",)]
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # the checks of schema 0041 are back
            conn.execute(insert(t.plugin_deliveries).values(delivery))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0042") :]


def test_0044_keeps_triage_threads_and_a_project_switch_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0043")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0044")
    with live.connect(hub_db) as conn:
        assert one(conn, select(t.projects.c.triage_enabled).where(t.projects.c.id == ids["project"])) is True
        chat = one(conn, insert(t.chats).values(title="Triage: p", created_by=ids["user"]).returning(t.chats.c.id))
        row = {"project_id": ids["project"], "chat_id": chat}
        conn.execute(insert(t.triage_chats).values({**row, "plan_id": "p"}))
        other = one(conn, insert(t.chats).values(title="Triage: demo", created_by=ids["user"]).returning(t.chats.c.id))
        conn.execute(insert(t.triage_chats).values({**row, "chat_id": other, "plan_id": None}))
        with pytest.raises(errors.UniqueViolation):  # a project without a plan has one triage chat, NULL counting once
            conn.execute(insert(t.triage_chats).values({**row, "plan_id": None, "chat_id": chat}))
    move_to(hub_db, "0043", down=True)
    assert not {"triage_chats", "run_triage"} & tables(hub_db)
    assert "triage_enabled" not in columns(hub_db, "projects")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0044") :]


def test_0045_lets_a_decision_be_of_category_triage_and_going_back_deletes_those(hub_db):
    move_to(hub_db, "0044")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        with pytest.raises(errors.CheckViolation):
            conn.execute(_decision_row(ids, run_id, "p").values(category="triage"))
    move_to(hub_db, "0045")
    with live.connect(hub_db) as conn:
        conn.execute(_decision_row(ids, run_id, "p").values(category="triage"))
        kept = one(conn, _decision_row(ids, run_id, "p"))
    move_to(hub_db, "0044", down=True)
    assert query(hub_db, select(hub_tables.decisions.c.id)) == [(kept,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0045") :]


def test_0047_keeps_tasks_one_active_sprint_and_links_of_one_kind_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0047")
    k = hub_tables.tasks
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        sprint = {"project_id": ids["project"], "created_by": ids["user"], "state": "active"}
        conn.execute(insert(k.sprints).values(name="Sprint 1", **sprint))
        with pytest.raises(errors.UniqueViolation):  # one active sprint per project
            conn.execute(insert(k.sprints).values(name="Sprint 2", **sprint))
    with live.connect(hub_db) as conn:
        values = {"project_id": ids["project"], "number": 1, "title": "Cancel", "status": "todo", "label": {}}
        task = one(conn, insert(k.items).values(**values, created_by=ids["user"]).returning(k.items.c.id))
        link = {"task_id": task, "created_by": ids["user"]}
        conn.execute(insert(k.links).values(kind="pull", url="https://example.invalid/pull/1", **link))
        with pytest.raises(errors.CheckViolation):  # a plan step link names no URL
            conn.execute(insert(k.links).values(kind="plan_step", plan_id="p", step_id="1", url="https://x", **link))
    move_to(hub_db, "0046", down=True)
    assert not pg.TASKS_TABLES & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0047") :]


def test_0048_holds_every_worker_unlocked_checks_the_commit_and_the_report_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0047")
    workers = hub_tables.workers
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(
            conn, _token(ids, kind="worker", token_hash="4" * 64, host="mac").returning(hub_tables.tokens.c.id)
        )
        worker = one(conn, _worker_row(ids, token_id, "mac", 1))
    move_to(hub_db, "0048")
    added = {"version_locked", "agent_commit", "self_update", "self_update_since"}
    assert added <= columns(hub_db, "workers")
    shown = select(workers.c.version_locked, workers.c.agent_commit, workers.c.self_update, workers.c.self_update_since)
    assert query(hub_db, shown.where(workers.c.id == worker)) == [(False, None, None, None)]
    report = {"state": "waiting", "nightly_commit": "f" * 40}
    with live.connect(hub_db) as conn:
        for bad in ({"agent_commit": "ca3e9af"}, {"agent_commit": "F" * 40}, {"self_update": ["waiting"]}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(update(workers).values(**bad).where(workers.c.id == worker))
        good = {
            "version_locked": True,
            "agent_commit": "a" * 64,
            "self_update": report,
            "self_update_since": func.now(),
        }
        conn.execute(update(workers).values(**good).where(workers.c.id == worker))
    assert query(hub_db, shown.where(workers.c.id == worker))[0][:3] == (True, "a" * 64, report)
    move_to(hub_db, "0047", down=True)
    assert not added & columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0048") :]


def test_0049_gives_every_run_an_empty_seen_audience_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0048")
    runs = hub_tables.runs
    with live.connect(hub_db) as conn:
        run_id = one(conn, _author_run(seed(conn)))
    move_to(hub_db, "0049")
    assert "seen_audience" in columns(hub_db, "runs")
    assert query(hub_db, select(runs.c.seen_audience).where(runs.c.id == run_id)) == [([],)]
    with live.connect(hub_db) as conn:
        conn.execute(update(runs).values(seen_audience=["chat:5", "grant:demo:internal"]).where(runs.c.id == run_id))
    assert query(hub_db, select(runs.c.seen_audience).where(runs.c.id == run_id)) == [
        (["chat:5", "grant:demo:internal"],)
    ]
    move_to(hub_db, "0048", down=True)
    assert "seen_audience" not in columns(hub_db, "runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0049") :]


def test_0053_keeps_a_workers_kg_sync_report_an_object_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0052")
    workers = hub_tables.workers
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(
            conn, _token(ids, kind="worker", token_hash="5" * 64, host="mac").returning(hub_tables.tokens.c.id)
        )
        worker = one(conn, _worker_row(ids, token_id, "mac", 1))
    move_to(hub_db, "0053")
    assert "kg_sync" in columns(hub_db, "workers")
    shown = select(workers.c.kg_sync).where(workers.c.id == worker)
    assert query(hub_db, shown) == [(None,)]
    report = {"projects": [{"project": "demo", "checked_at": "2026-10-19T00:00:00+00:00", "sources": []}]}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute(update(workers).values(kg_sync=["demo"]).where(workers.c.id == worker))
    with live.connect(hub_db) as conn:
        conn.execute(update(workers).values(kg_sync=report).where(workers.c.id == worker))
    assert query(hub_db, shown) == [(report,)]
    move_to(hub_db, "0052", down=True)
    assert "kg_sync" not in columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0053") :]


def test_0062_holds_every_worker_unshared_and_going_back_drops_the_column(hub_db):
    move_to(hub_db, "0061")
    workers = hub_tables.workers
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(
            conn, _token(ids, kind="worker", token_hash="6" * 64, host="mac").returning(hub_tables.tokens.c.id)
        )
        worker = one(conn, _worker_row(ids, token_id, "mac", 1))
    move_to(hub_db, "0062")
    shown = select(workers.c.shared).where(workers.c.id == worker)
    assert query(hub_db, shown) == [(False,)]
    with live.connect(hub_db) as conn:
        conn.execute(update(workers).values(shared=True).where(workers.c.id == worker))
    assert query(hub_db, shown) == [(True,)]
    move_to(hub_db, "0061", down=True)
    assert "shared" not in columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0062") :]


def test_0063_makes_telegrams_codes_link_codes_of_kind_telegram_and_going_back_keeps_those_alone(hub_db):
    move_to(hub_db, "0062")
    old = table("telegram_links", column("user_id"), column("code_hash", Text), column("expires_at"))
    soon = func.now() + timedelta(minutes=10)
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(insert(old).values(user_id=ids["user"], code_hash="a" * 64, expires_at=soon))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0063")
    codes = hub_tables.channel_link_codes
    assert "telegram_links" not in tables(hub_db)
    assert query(hub_db, select(codes.c.code_hash, codes.c.kind)) == [("a" * 64, "telegram")]
    named = select(PG_CONSTRAINT.c.conname).where(
        PG_CONSTRAINT.c.conrelid == cast(literal("channel_link_codes", Text), REGCLASS)
    )
    assert all(name.startswith("channel_link_codes_") for (name,) in query(hub_db, named))
    with live.connect(hub_db) as conn:
        conn.execute(insert(codes).values(user_id=ids["user"], kind="northwind", code_hash="b" * 64, expires_at=soon))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(codes).values(user_id=ids["user"], kind="web", code_hash="c" * 64, expires_at=soon))
        with pytest.raises(errors.NotNullViolation):  # no default: each code names its kind
            conn.execute(insert(codes).values(user_id=ids["user"], code_hash="d" * 64, expires_at=soon))
    move_to(hub_db, "0062", down=True)
    assert query(hub_db, select(old.c.code_hash)) == [("a" * 64,)]  # the northwind code went, Telegram's stays
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0063") :]


def test_0064_lets_a_version_in_review_be_withdrawn_and_going_back_makes_it_a_draft_again(hub_db):
    move_to(hub_db, "0063")
    s = hub_tables.srs
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        document = {"project_id": ids["project"], "slug": "demo-shop", "title": "Demo shop", "created_by": ids["user"]}
        doc = one(conn, insert(s.documents).values(**document, label={"level": "internal"}).returning(s.documents.c.id))
        version = {"document_id": doc, "author_id": ids["user"], "content_sha256": "a" * 64, "submitted_at": func.now()}
        conn.execute(insert(s.versions).values(number=1, state="in_review", round=1, **version))
        with pytest.raises(errors.CheckViolation):  # 0046 knows no withdrawn version
            conn.execute(update(s.versions).values(state="withdrawn", decided_at=func.now()))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0064")
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # a withdrawn version carries the moment it was withdrawn
            conn.execute(update(s.versions).values(state="withdrawn"))
        conn.execute(update(s.versions).values(state="withdrawn", decided_at=func.now()))
    assert query(hub_db, select(s.versions.c.state)) == [("withdrawn",)]
    move_to(hub_db, "0063", down=True)
    assert query(hub_db, select(s.versions.c.state, s.versions.c.decided_at)) == [("draft", None)]
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0064") :]


def test_0065_adds_the_read_of_nightly_and_the_update_now_of_a_worker_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0064")
    workers, nightly = hub_tables.workers, hub_tables.hub_nightly
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(
            conn, _token(ids, kind="worker", token_hash="4" * 64, host="mac").returning(hub_tables.tokens.c.id)
        )
        worker = one(conn, _worker_row(ids, token_id, "mac", 1))
    move_to(hub_db, "0065")
    added = {"update_requested_at", "update_ended_at", "update_outcome", "update_reason"}
    assert added <= columns(hub_db, "workers")
    assert columns(hub_db, "hub_nightly") == {"id", "commit_sha", "read_at"}
    shown = select(*(workers.c[name] for name in sorted(added))).where(workers.c.id == worker)
    assert query(hub_db, shown) == [(None, None, None, None)]
    asked, ended = {"update_requested_at": func.now()}, {"update_ended_at": func.now()}
    bad_requests = (
        ended | {"update_outcome": "current"},  # an end without a request
        asked | ended,  # an end without an outcome
        asked | {"update_outcome": "current"},  # an outcome without an end
        asked | ended | {"update_outcome": "stuck"},
        asked | {"update_reason": "why"},  # a reason without an outcome
    )
    with live.connect(hub_db) as conn:
        for bad in bad_requests:
            with pytest.raises(errors.CheckViolation):
                conn.execute(update(workers).values(**bad).where(workers.c.id == worker))
        conn.execute(update(workers).values(**asked).where(workers.c.id == worker))
        done = ended | {"update_outcome": "failed", "update_reason": "pip exited 1"}
        conn.execute(update(workers).values(**done).where(workers.c.id == worker))
        for bad in ({"id": 2, "commit_sha": "a" * 40}, {"commit_sha": "ca3e9af"}, {"commit_sha": "A" * 40}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(nightly).values(read_at=func.now(), **bad))
        conn.execute(insert(nightly).values(commit_sha="b" * 40, read_at=func.now()))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(nightly).values(commit_sha="c" * 64, read_at=func.now()))
    assert query(hub_db, select(workers.c.update_outcome, workers.c.update_reason)) == [("failed", "pip exited 1")]
    assert query(hub_db, select(nightly.c.id, nightly.c.commit_sha)) == [(1, "b" * 40)]
    move_to(hub_db, "0064", down=True)
    assert not added & columns(hub_db, "workers")
    assert not columns(hub_db, "hub_nightly")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0065") :]


def test_0066_adds_the_sealed_oauth_columns_to_accounts_all_set_or_all_null_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0065")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0066")
    accounts = hub_tables.accounts
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        secret = insert(hub_tables.secrets).values(
            owner_id=ids["user"],
            name="claude-o",
            kind="env",
            env_var="CLAUDE_CODE_OAUTH_TOKEN",
            sealed=b"s" * 20,
            nonce=b"n" * 12,
            key_id="0123abcd",
        )
        secret_id = conn.execute(secret.returning(hub_tables.secrets.c.id)).scalar_one()
        conn.execute(insert(accounts).values(secret_id=secret_id))  # no tokens: every account that exists
        conn.execute(
            update(accounts)
            .values(oauth_sealed=b"x", oauth_nonce=b"n", oauth_key_id="k")
            .where(accounts.c.secret_id == secret_id)
        )
        with pytest.raises(errors.CheckViolation):  # a set is whole or absent
            conn.execute(update(accounts).values(oauth_sealed=None).where(accounts.c.secret_id == secret_id))
    move_to(hub_db, "0065", down=True)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0066") :]


def test_0068_keeps_user_emails_one_member_an_address_whatever_its_case_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0067")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0068")
    emails, users = hub_tables.user_emails, hub_tables.users
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        other = one(conn, insert(users).values(login="lumen-dev", github_id=2).returning(users.c.id))
        conn.execute(insert(emails).values(user_id=ids["user"], email="Octo@Northwind.example"))
        with pytest.raises(errors.UniqueViolation):  # an address is one member's, whatever its case
            conn.execute(insert(emails).values(user_id=other, email="octo@northwind.EXAMPLE"))
        for wrong in (
            "octo",
            "octo@northwind",
            "oc to@northwind.example",
            "a@b@northwind.example",
            "x" * 250 + "@a.bc",
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(emails).values(user_id=other, email=wrong))
        conn.execute(insert(emails).values(user_id=other, email="dev@lumen.example"))
        conn.execute(delete(users).where(users.c.id == other))  # a member's emails go with the member
    assert query(hub_db, select(emails.c.email)) == [("Octo@Northwind.example",)]
    move_to(hub_db, "0067", down=True)
    assert "user_emails" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0068") :]


def test_0069_keeps_srs_findings_with_a_source_each_and_going_back_drops_them_and_the_review_run(hub_db):
    move_to(hub_db, "0068")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0069")
    s = hub_tables.srs
    f = s.findings
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        document = {"project_id": ids["project"], "slug": "demo-shop", "title": "Demo shop", "created_by": ids["user"]}
        doc = one(conn, insert(s.documents).values(**document, label={"level": "internal"}).returning(s.documents.c.id))
        version = {"document_id": doc, "number": 1, "author_id": ids["user"], "content_sha256": "a" * 64}
        version_id = one(conn, insert(s.versions).values(**version).returning(s.versions.c.id))
        shown = [{"kind": "code", "ref": "UC PAY-1"}]
        found = {"document_id": doc, "version_id": version_id, "kind": "contradiction", "level": "decide"}
        found |= {"summary": "Two limits of retries", "label": {"level": "internal"}}
        conn.execute(insert(f).values(**found, sources=shown))
        for wrong in (
            {"sources": []},  # no source, no conflict
            {"sources": {"kind": "code"}},
            {"sources": shown, "kind": "typo"},
            {"sources": shown, "level": "urgent"},
            {"sources": shown, "summary": ""},
            {"sources": shown, "resolution": "settled"},  # an open finding carries nothing of a settling
            {"sources": shown, "status": "resolved", "resolution": "settled"},  # a settled one carries its moment
            {"sources": shown, "status": "gone", "resolution": "x", "settled_at": func.now()},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(f).values({**found, **wrong}))
        conn.execute(insert(f).values(**found, sources=shown, status="waived", resolution="x", settled_at=func.now()))
    assert query(hub_db, select(f.c.status, f.c.resolution_sources).order_by(f.c.id)) == [
        ("open", []),
        ("waived", []),
    ]
    assert "review_run_id" in columns(hub_db, "srs_versions")
    move_to(hub_db, "0068", down=True)
    assert "srs_findings" not in tables(hub_db)
    assert "review_run_id" not in columns(hub_db, "srs_versions")
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0069") :]


def test_0070_takes_settle_chats_and_their_srs_rows_and_going_back_makes_them_group_chats(hub_db):
    move_to(hub_db, "0069")
    before = query(hub_db, SNAPSHOT)
    t, s = hub_tables, hub_tables.srs
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        profile = {"project_id": ids["project"], "handle": "ba", "name": "BA", "color": "#336699"}
        profile |= {"permissions": {}, "created_by": ids["user"]}
        profile_id = one(conn, insert(t.agent_profiles).values(profile).returning(t.agent_profiles.c.id))
        settle = {"title": "Conflicts of demo-shop v1", "created_by": ids["user"], "kind": "settle"}
        with pytest.raises(errors.CheckViolation):  # 0050 knows group and direct chats alone
            conn.execute(insert(t.chats).values(**settle, direct_profile_id=profile_id))
    move_to(hub_db, "0070")
    with live.connect(hub_db) as conn:
        pairs = ({"direct_profile_id": None}, {"direct_profile_id": profile_id, "direct_user_id": ids["user"]})
        for wrong in pairs:  # a settle chat names its agent, and no person
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t.chats).values(**settle, **wrong))
        chat = one(conn, insert(t.chats).values(**settle, direct_profile_id=profile_id).returning(t.chats.c.id))
        twin = one(conn, insert(t.chats).values(**settle, direct_profile_id=profile_id).returning(t.chats.c.id))
        message = {"chat_id": chat, "seq": 1, "author_user_id": ids["user"], "body": "keep 3", "label": []}
        message_id = one(conn, insert(t.chat_messages).values(message).returning(t.chat_messages.c.id))
        mention = {"message_id": message_id, "ordinal": 0, "name": "ba", "profile_id": profile_id}
        conn.execute(insert(t.chat_mentions).values(**mention, via="settle"))
        document = {"project_id": ids["project"], "slug": "demo-shop", "title": "Demo shop", "created_by": ids["user"]}
        doc = one(conn, insert(s.documents).values(**document, label={"level": "internal"}).returning(s.documents.c.id))
        version = {"document_id": doc, "number": 1, "author_id": ids["user"], "content_sha256": "a" * 64}
        version_id = one(conn, insert(s.versions).values(**version).returning(s.versions.c.id))
        opened = {"version_id": version_id, "chat_id": chat, "root_message_id": message_id}
        conn.execute(insert(s.settle_chats).values(opened))
        with pytest.raises(errors.UniqueViolation):  # one chat a version
            conn.execute(insert(s.settle_chats).values({**opened, "chat_id": twin}))
        found = {"document_id": doc, "version_id": version_id, "kind": "contradiction", "level": "decide"}
        found |= {"summary": "Two limits", "label": {"level": "internal"}, "sources": [{"kind": "code", "ref": "X"}]}
        conn.execute(insert(s.findings).values(**found))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(s.findings).values(**found, commit_authors={"a": "b"}))
    assert query(hub_db, select(s.findings.c.commit_authors)) == [([],)]
    move_to(hub_db, "0069", down=True)
    c, m = t.chats, t.chat_mentions
    kinds = query(hub_db, select(c.c.kind, c.c.direct_profile_id).where(c.c.id.in_([chat, twin])))
    assert kinds == [("group", None), ("group", None)]
    assert query(hub_db, select(m.c.via)) == [("thread",)]
    assert "srs_settle_chats" not in tables(hub_db)
    assert "commit_authors" not in columns(hub_db, "srs_findings")
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0070") :]


def test_0071_keeps_one_srs_approval_tasks_row_a_version_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0070")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0071")
    s = hub_tables.srs
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        document = {"project_id": ids["project"], "slug": "demo-shop", "title": "Demo shop", "created_by": ids["user"]}
        doc = one(conn, insert(s.documents).values(**document, label={"level": "internal"}).returning(s.documents.c.id))
        versions = [
            one(
                conn,
                insert(s.versions)
                .values(document_id=doc, number=number, author_id=ids["user"], content_sha256="a" * 64)
                .returning(s.versions.c.id),
            )
            for number in (1, 2)
        ]
        done = {"version_id": versions[0], "approved_by": ids["user"]}
        conn.execute(insert(s.approval_tasks).values(done))
        with pytest.raises(errors.UniqueViolation):  # one row a version
            conn.execute(insert(s.approval_tasks).values(done))
        with pytest.raises(errors.CheckViolation):  # its outcome is an object
            conn.execute(insert(s.approval_tasks).values(version_id=versions[1], approved_by=ids["user"], outcome=[]))
    a = s.approval_tasks
    assert query(hub_db, select(a.c.previous_version, a.c.split_run_id, a.c.outcome)) == [(None, None, {})]
    move_to(hub_db, "0070", down=True)
    assert "srs_approval_tasks" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0071") :]


def test_0072_drops_the_chat_budget_and_going_back_puts_it_back_at_5(hub_db):
    move_to(hub_db, "0071")
    before = query(hub_db, SNAPSHOT)
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        chat_id = one(conn, insert(t.chats).values(title="Ops", created_by=ids["user"]).returning(t.chats.c.id))
        conn.execute(update(CHATS_0032).values(budget_usd=20).where(CHATS_0032.c.id == chat_id))
    move_to(hub_db, "0072")
    assert "budget_usd" not in columns(hub_db, "chats")
    assert query(hub_db, select(t.chats.c.title)) == [("Ops",)]
    move_to(hub_db, "0071", down=True)
    assert query(hub_db, select(CHATS_0032.c.budget_usd)) == [(5.0,)]  # what the creator set is gone
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(CHATS_0032).values(budget_usd=0).where(CHATS_0032.c.id == chat_id))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0072") :]


def test_0073_keeps_canvases_claims_revs_and_evidence_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0073")
    k = hub_tables.canvas
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "number": 1, "cell": "problem", "text": "Shops run out", "label": {}, **owner}
        claim_id = one(conn, insert(k.claims).values(**claim).returning(k.claims.c.id))
        with pytest.raises(errors.UniqueViolation):  # a claim's number is the project's, never given twice
            conn.execute(insert(k.claims).values(**{**claim, "cell": "solution"}))
        with pytest.raises(errors.CheckViolation):  # nine cells, no tenth
            conn.execute(insert(k.claims).values(**{**claim, "number": 2, "cell": "moon"}))
        rev = {"claim_id": claim_id, "rev": 1, "content": {"cell": "problem"}, "change": "create", "actor": "person"}
        conn.execute(insert(k.revs).values(**rev, user_id=ids["user"]))
        with pytest.raises(errors.CheckViolation):  # a person's rev names the person
            conn.execute(insert(k.revs).values(**{**rev, "rev": 2}))
        piece = {"claim_id": claim_id, "kind": "simulation", "direction": "supports", "summary": "x", "label": {}}
        with pytest.raises(errors.CheckViolation):  # a simulation is synthetic
            conn.execute(insert(k.evidence).values(**piece, actor="hub"))
        conn.execute(insert(k.evidence).values(**piece, actor="hub", synthetic=True))
    move_to(hub_db, "0072", down=True)
    assert not pg.CANVAS_TABLES & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0073") :]


def test_0074_keeps_signal_keys_ingest_keys_and_signals_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0074")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        key = one(
            conn,
            insert(t.signal_keys).values(name="kb.search.hits", kind="number", **owner).returning(t.signal_keys.c.id),
        )
        with pytest.raises(errors.CheckViolation):  # a key's name has two to six dotted parts
            conn.execute(insert(t.signal_keys).values(name="hits", kind="number", **owner))
        ingest = {"name": "northwind-kb", "token_hash": "b" * 64, "max_level": "internal", **owner}
        ingest_id = one(conn, insert(t.signal_ingest_keys).values(**ingest).returning(t.signal_ingest_keys.c.id))
        with pytest.raises(errors.UniqueViolation):  # one live key of a name in a project
            conn.execute(insert(t.signal_ingest_keys).values(**{**ingest, "token_hash": "c" * 64}))
        signal = {
            "project_id": ids["project"],
            "key_id": key,
            "value": 0.25,
            "measured_at": func.now(),
            "label": {"level": "internal"},
            "via": "ingest",
            "ingest_key_id": ingest_id,
            "batch_id": UUID(int=1),
            "external_id": "a-1",
        }
        conn.execute(insert(t.signals).values(**signal))
        with pytest.raises(errors.UniqueViolation):  # an ingest key sends an external id once
            conn.execute(insert(t.signals).values(**signal))
        with pytest.raises(errors.CheckViolation):  # a number or a text, never both
            conn.execute(insert(t.signals).values(**{**signal, "external_id": "a-2", "text": "slow"}))
        with pytest.raises(errors.CheckViolation):  # pushed by an ingest key names no member
            conn.execute(insert(t.signals).values(**{**signal, "external_id": "a-3", "user_id": ids["user"]}))
    move_to(hub_db, "0073", down=True)
    assert not pg.SIGNAL_TABLES & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0074") :]


def test_0075_keeps_canvas_proposals_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0075")
    k = hub_tables.canvas
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "number": 1, "cell": "problem", "text": "Shops run out", "label": {}, **owner}
        claim_id = one(conn, insert(k.claims).values(**claim).returning(k.claims.c.id))
        made = {"canvas_id": canvas, "fields": {"cell": "problem"}, "reason": "brainstorm", "label": {}}
        agent = {"actor": "agent", "user_id": ids["user"]}
        conn.execute(insert(k.proposals).values(kind="create", **made, **agent))
        conn.execute(insert(k.proposals).values(kind="change", claim_id=claim_id, base_rev=1, **made, **agent))
        decided = {"decided_by": ids["user"], "decided_at": func.now()}
        conn.execute(insert(k.proposals).values(kind="create", status="rejected", **made, **agent, **decided))
        for bad in (
            {"kind": "change", **agent},  # a change names its claim and base rev
            {"kind": "create", "base_rev": 1, **agent},  # a new claim has no base rev
            {"kind": "create", "actor": "agent"},  # an agent's proposal names the member it was for
            {"kind": "create", "status": "accepted", **agent, **decided},  # accepted names the claim and the rev
            {"kind": "create", "status": "rejected", **agent},  # rejected names who decided
            {"kind": "create", "status": "done", **agent},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(k.proposals).values(**{**made, **bad}))
        accepted = {"status": "accepted", "claim_id": claim_id, "rev": 1, **decided}
        conn.execute(insert(k.proposals).values(kind="create", **made, **agent, **accepted))
    move_to(hub_db, "0074", down=True)
    assert not pg.CANVAS_PROPOSAL_TABLES & tables(hub_db)
    assert pg.CANVAS_TABLES <= tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0075") :]


def test_0076_keeps_judgings_and_the_basis_of_hub_evidence_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0076")
    k, t = hub_tables.canvas, hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "number": 1, "cell": "problem", "text": "Shops run out", "label": {}, **owner}
        claim_id = one(conn, insert(k.claims).values(**claim).returning(k.claims.c.id))
        key_id = one(
            conn,
            insert(t.signal_keys)
            .values(name="pantry.feedback", kind="feedback", **owner)
            .returning(t.signal_keys.c.id),
        )
        piece = {"claim_id": claim_id, "kind": "signal", "direction": "supports", "summary": "met", "label": {}}
        checked = {"check": "number", "value": 0.4, "samples": 3, "result": "met"}
        evidence_id = one(
            conn,
            insert(k.evidence)
            .values(**piece, actor="hub", basis=checked, rests_on_run=True)
            .returning(k.evidence.c.id),
        )
        person = {**piece, "kind": "interview", "actor": "person", "user_id": ids["user"]}
        for bad in (
            {**piece, "actor": "hub", "basis": [1, 2]},  # a basis is an object
            {**person, "basis": checked},  # only the hub says what evidence rests on
            {**person, "rests_on_run": True},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(k.evidence).values(**bad))
        made = {"canvas_id": canvas, "kind": "change", "claim_id": claim_id, "base_rev": 1, "label": {}}
        conn.execute(
            insert(k.proposals).values(
                **made, fields={"status": "validated"}, reason="value check", actor="hub", evidence_id=evidence_id
            )
        )
        item = {
            "canvas_id": canvas,
            "claim_id": claim_id,
            "source": "signal",
            "kind": "feedback",
            "key_id": key_id,
            "text": "We reorder every Monday",
            "label": {"level": "internal"},
            "measured_at": func.now(),
        }
        conn.execute(insert(k.judgings).values(**item))
        judged = {"verdict": "supports", "reason": "a shop owner says so", "judged_at": func.now()}
        conn.execute(insert(k.judgings).values(**item, **judged))
        evidence = {**item, "source": "evidence", "kind": "interview", "key_id": None, "evidence_id": evidence_id}
        conn.execute(insert(k.judgings).values(**evidence, **judged, verdict_evidence_id=evidence_id))
        for bad in (
            {"key_id": None},  # feedback names its key
            {"kind": "interview"},  # a signal judged is feedback
            {**evidence, "kind": "doc"},  # evidence judged is an interview, an experiment or a market figure
            {"verdict": "maybe", "reason": "x", "judged_at": func.now()},
            {"verdict": "supports"},  # a verdict says why and when
            {"reason": "x"},
            {"verdict_evidence_id": evidence_id},  # only a verdict writes evidence
            {"text": ""},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(k.judgings).values(**{**item, **bad}))
    move_to(hub_db, "0075", down=True)
    assert not pg.CANVAS_JUDGING_TABLES & tables(hub_db)
    assert not {"basis", "rests_on_run"} & columns(hub_db, "canvas_evidence")
    assert "evidence_id" not in columns(hub_db, "canvas_proposals")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0076") :]


def test_0077_keeps_baselines_and_hub_events_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0077")
    k, t = hub_tables.canvas, hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "number": 1, "cell": "problem", "text": "Shops run out", "label": {}, **owner}
        claim_id = one(conn, insert(k.claims).values(**claim).returning(k.claims.c.id))
        conn.execute(insert(t.hub_events).values(project_id=ids["project"], kind="canvas.claim", payload={"v": 1}))
        for bad in ({"kind": "Canvas.Claim"}, {"kind": "canvas"}, {"payload": [1]}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(
                    insert(t.hub_events).values({"project_id": ids["project"], "kind": "a.b", "payload": {}} | bad)
                )
        weekly = {"canvas_id": canvas, "number": 1, "kind": "weekly", "week": "2026-W43", "label": {}}
        weekly |= {"due_at": func.now(), "time_zone": "UTC"}
        baseline = one(conn, insert(k.baselines).values(weekly).returning(k.baselines.c.id))
        pushed = {"canvas_id": canvas, "number": 2, "kind": "push", "label": {}, "created_by": ids["user"]}
        conn.execute(insert(k.baselines).values(pushed))
        for bad in (
            {"week": None},  # a weekly one names its week
            {"kind": "push"},  # one opened at once has no week, and names who opened it
            {"week": "2026-43"},
            {"status": "approved"},  # approved holds when and its snapshot
            {"status": "approved", "approved_at": func.now(), "snapshot": {"CL-1": 1}},
            {"status": "expired"},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(k.baselines).values({**weekly, "number": 9, "week": "2026-W44"} | bad))
        with pytest.raises(errors.UniqueViolation):  # once a week per canvas
            conn.execute(insert(k.baselines).values({**weekly, "number": 9}))
        item = {"baseline_id": baseline, "claim_id": claim_id, "kind": "status", "from_status": "assumption"}
        item |= {
            "at_status": "testing",
            "to_status": "testing",
            "claim_rev": 2,
            "label": {},
            "proposers": [ids["user"]],
        }
        conn.execute(insert(k.baseline_items).values(item))
        decided = {"decision": "accepted", "decided_by": ids["user"], "decided_at": func.now()}
        for bad in (
            {"to_status": None},  # a change of status names the status it asks
            {"kind": "overdue"},  # an overdue card names its deadline and asks no status
            {"kind": "new", "to_status": "testing"},
            {"proposal_id": 1},  # only the value check's names a proposal
            {"decision": "extended", "decided_by": ids["user"], "decided_at": func.now()},  # an overdue card's
            {"decision": "accepted"},  # a member's decision says who and when
            {"kind": "new", "to_status": "assumption", **decided},  # a new claim is the hub's to include
            {**decided, "new_deadline": "2026-12-01"},  # only an extension gives a deadline
            {"reason": "x"},  # a reason goes with a decision
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(k.baseline_items).values({**item, "baseline_id": baseline} | bad))
        rev = {"claim_id": claim_id, "rev": 1, "content": {}, "change": "edit", "actor": "hub"}
        with pytest.raises(errors.CheckViolation):  # only a baseline's decision names one
            conn.execute(insert(k.revs).values({**rev, "baseline_id": baseline}))
        conn.execute(insert(k.revs).values({**rev, "change": "baseline", "baseline_id": baseline}))
        plugin_id = one(conn, insert(t.plugins).values(name="loop", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        granted = {"project_id": ids["project"], "plugin_id": plugin_id, "permissions": ["runs:read", "canvas:read"]}
        conn.execute(insert(t.project_plugins).values(granted | {"enabled_by": ids["user"], "granted_by": ids["user"]}))
        delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "contribution": "loop", "payload": {"v": 1}}
        for kind in ("canvas.claim", "canvas.baseline", "signal.posted", "run.state"):
            conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": kind}))
        notice = {"user_id": ids["user"], "kind": "notice", "project_id": ids["project"], "title": "Baseline 1"}
        conn.execute(insert(t.notifications).values({**notice, "notice_kind": "canvas_baseline"}))
    move_to(hub_db, "0076", down=True)
    assert not pg.CANVAS_BASELINE_TABLES & tables(hub_db)
    assert "baseline_id" not in columns(hub_db, "canvas_claim_revs")
    assert query(hub_db, select(t.plugin_deliveries.c.kind)) == [("run.state",)]
    assert query(hub_db, select(t.project_plugins.c.permissions)) == [(["runs:read"],)]
    assert query(hub_db, select(t.notifications.c.id)) == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0077") :]


def test_0078_keeps_what_a_claim_links_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0078")
    k = hub_tables.canvas
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "cell": "solution", "text": "One tap reorders", "label": {}, **owner}
        conn.execute(insert(k.claims).values(number=1, **claim))  # links nothing by default
        linked = {"use_cases": ["UC ORD-1"], "signal_keys": ["pantry.stock.outs_per_week"]}
        conn.execute(insert(k.claims).values(number=2, **claim, **linked))
        for bad in ({"use_cases": [f"UC ORD-{n}" for n in range(21)]}, {"signal_keys": [f"a.b{n}" for n in range(21)]}):
            with pytest.raises(errors.CheckViolation):  # at most 20 of each
                conn.execute(insert(k.claims).values(number=3, **claim, **bad))
    held = select(k.claims.c.number, k.claims.c.use_cases, k.claims.c.signal_keys).order_by(k.claims.c.number)
    assert query(hub_db, held) == [(1, [], []), (2, ["UC ORD-1"], ["pantry.stock.outs_per_week"])]
    move_to(hub_db, "0077", down=True)
    assert not {"use_cases", "signal_keys"} & columns(hub_db, "canvas_claims")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0078") :]


def test_0079_keeps_the_revisions_of_autonomy_policies_and_proposals_of_one_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0078")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    proposal = {"project_id": ids["project"], "change": {"set": {}, "unset": []}, "summary": "s", "base_version": 0}
    proposal["proposed_by"] = ids["user"]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0043 knows no policy proposal
        conn.execute(insert(t.builder_proposals).values({**proposal, "kind": "policy"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0079")
    assert columns(hub_db, "autonomy_policies") == {
        "project_id",
        "revision",
        "body",
        "note",
        "created_by",
        "created_at",
    }
    row = {"project_id": ids["project"], "revision": 1, "body": {"merge": {"hold_until": "merged"}}}
    row["created_by"] = ids["user"]
    notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "builder_proposal", "title": "Policy"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.autonomy_policies).values(row))
        conn.execute(insert(t.autonomy_policies).values({**row, "revision": 2, "body": {}, "note": "all defaults"}))
        for bad in (
            insert(t.autonomy_policies).values(row),  # one row per revision of a project
            insert(t.autonomy_policies).values({**row, "revision": 0}),
            insert(t.autonomy_policies).values({**row, "revision": 3, "body": ["merge"]}),
            insert(t.autonomy_policies).values({**row, "revision": 3, "note": ""}),
            insert(t.autonomy_policies).values({**row, "revision": 3, "note": "x" * 1001}),
            insert(t.builder_proposals).values({**proposal, "kind": "secrets"}),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
        conn.execute(insert(t.builder_proposals).values({**proposal, "kind": "policy"}))
        conn.execute(insert(t.builder_proposals).values({**proposal, "kind": "agent", "target": {"agent": "r"}}))
        conn.execute(insert(t.notifications).values({**notice, "details": {"proposal": 1, "kind": "policy"}}))
        conn.execute(insert(t.notifications).values({**notice, "details": {"proposal": 2, "kind": "agent"}}))
    p, n = t.builder_proposals, t.notifications
    assert query(hub_db, select(t.autonomy_policies.c.revision).order_by(t.autonomy_policies.c.revision)) == [
        (1,),
        (2,),
    ]
    # Going back drops the policies, and the proposals of a change of one with their notices.
    move_to(hub_db, "0078", down=True)
    assert "autonomy_policies" not in tables(hub_db)
    assert query(hub_db, select(p.c.kind)) == [("agent",)]
    assert query(hub_db, select(n.c.details["kind"].as_string())) == [("agent",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n))
        conn.execute(delete(p))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0079") :]


def test_0080_takes_forge_secrets_with_a_url_prefix_and_an_end_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0079")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    sealed = {"sealed": b"s" * 17, "nonce": b"n" * 12, "key_id": "0123abcd"}
    prefix = "https://gitlab.example.org/northwind"
    forge = {"owner_id": ids["user"], "name": "gitlab-merge", "kind": "forge", "url_prefix": prefix, **sealed}
    forge["expires_at"] = func.now() + DAY
    git = {"owner_id": ids["user"], "name": "gitlab-push", "kind": "git", "url_prefix": prefix, "username": "oauth2"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.secrets).values({**git, **sealed}))
        with pytest.raises(errors.CheckViolation):  # 0011 knows env and git alone
            conn.execute(insert(t.secrets).values(forge))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0080")
    with live.connect(hub_db) as conn:
        forge_id = one(conn, insert(t.secrets).values(forge).returning(t.secrets.c.id))
        conn.execute(insert(t.secret_bindings).values(secret_id=forge_id, project_id=ids["project"]))
        for bad in (
            {**forge, "name": "no-end", "expires_at": None},  # a forge secret always ends
            {**forge, "name": "no-prefix", "url_prefix": None},
            {**forge, "name": "with-user", "username": "oauth2"},  # GitLab reads the token from a header
            {**forge, "name": "other", "kind": "ssh"},
            {**git, **sealed, "name": "git-no-prefix", "url_prefix": None},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t.secrets).values(bad))
    s, b = t.secrets, t.secret_bindings
    assert query(hub_db, select(s.c.name, s.c.kind).order_by(s.c.name)) == [
        ("gitlab-merge", "forge"),
        ("gitlab-push", "git"),
    ]
    # Going back deletes the forge secrets and their bindings, and the checks of 0011 hold again.
    move_to(hub_db, "0079", down=True)
    assert query(hub_db, select(s.c.name, s.c.kind)) == [("gitlab-push", "git")]
    assert query(hub_db, select(func.count()).select_from(b)) == [(0,)]
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0080") :]


def test_0081_takes_the_merge_queue_and_judge_runs_on_no_plan_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0080")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    judge_run = {
        "project_id": ids["project"],
        "kind": "judge",
        "dispatched_by": ids["user"],
        "dispatched_via": "machine",
        "requested_runtime": "claude-code",
        "runtime": "claude-code",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": 600,
        "repos": [{"repo": "lumen", "branch": "plan/report"}],
    }
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # 0067 and 0017: a judge run is on a plan and a schedule
            conn.execute(insert(t.runs).values(judge_run))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0081")
    q, e = t.merge_queue, t.merge_events
    row = {
        "project_id": ids["project"],
        "repo": "lumen",
        "source": "plan",
        "plan_id": "report",
        "target_branch": "dev",
        "source_branch": "plan/report",
        "iid": 1,
    }
    with live.connect(hub_db) as conn:
        run_id = one(conn, insert(t.runs).values(judge_run).returning(t.runs.c.id))
        row_id = one(conn, insert(q).values(**row, judge_run_id=run_id).returning(q.c.id))
        line = {"project_id": ids["project"], "queue_id": row_id, "kind": "gate", "gate": 1, "passed": False}
        conn.execute(insert(e).values(line))
        for bad in (
            {**row, "iid": 2, "source": "fork"},
            {**row, "iid": 3, "state": "lost"},
            {**row, "iid": 4, "plan_id": None},  # a plan's merge request names its plan
            {**row, "iid": 0, "plan_id": "other"},
            {**row, "iid": 5, "plan_id": "other", "reason": "x" * 2001},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(q).values(bad))
        for bad in ({**line, "gate": None}, {**line, "gate": 8}, {**line, "kind": "pipeline"}, {**line, "kind": "x"}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(e).values(bad))
        with pytest.raises(errors.UniqueViolation):  # one merge request for each plan and repo
            conn.execute(insert(q).values({**row, "iid": 6}))
        conn.execute(insert(q).values({**row, "iid": 7, "source": "label", "plan_id": None}))
    assert query(hub_db, select(func.count()).select_from(e)) == [(1,)]
    # Going back drops the queue, deletes the judge runs on no plan and puts the checks of 0067 and 0017 back.
    move_to(hub_db, "0080", down=True)
    assert {"merge_queue", "merge_events"}.isdisjoint(tables(hub_db))
    assert query(hub_db, select(func.count()).select_from(t.runs).where(t.runs.c.kind == "judge")) == [(0,)]
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0081") :]


def test_0082_gives_one_merge_queue_turn_to_each_target_branch_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0081")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    q = t.merge_queue
    row = {"project_id": ids["project"], "repo": "lumen", "source": "label", "target_branch": "dev"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(q).values({**row, "iid": 1, "source_branch": "fix/a", "state": "testing"}))
        conn.execute(insert(q).values({**row, "iid": 2, "source_branch": "fix/b", "state": "ready"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0082")
    rows = select(q.c.iid, q.c.state, q.c.rebases).order_by(q.c.iid)
    assert query(hub_db, rows) == [(1, "testing", 0), (2, "ready", 0)]
    second = q.c.iid == 2
    with live.connect(hub_db) as conn:
        for state in ("rebasing", "testing", "merging"):  # !1 has the turn of dev
            with pytest.raises(errors.UniqueViolation):
                conn.execute(update(q).values(state=state).where(second))
        with pytest.raises(errors.CheckViolation):
            conn.execute(update(q).values(rebases=-1).where(second))
        main = {**row, "iid": 3, "source_branch": "fix/c", "target_branch": "main", "state": "merging"}
        conn.execute(insert(q).values(main))  # main has a turn of its own
        conn.execute(update(q).values(state="merged").where(q.c.iid == 1))
        conn.execute(update(q).values(state="rebasing", rebases=1).where(second))  # !1 merged: the turn is !2's
    assert query(hub_db, rows) == [(1, "merged", 0), (2, "rebasing", 1), (3, "merging", 0)]
    # Going back drops the index and the column and keeps the rows.
    move_to(hub_db, "0081", down=True)
    assert query(hub_db, SNAPSHOT) == before
    kept = select(q.c.iid, q.c.state).order_by(q.c.iid)
    assert query(hub_db, kept) == [(1, "merged"), (2, "rebasing"), (3, "merging")]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0082") :]


def test_0083_follows_a_merge_with_its_checks_reverts_and_samples_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0082")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    q, s = t.merge_queue, t.merge_samples
    row = {"project_id": ids["project"], "repo": "lumen", "source": "label", "target_branch": "dev"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(q).values({**row, "iid": 1, "source_branch": "fix/a", "state": "merged"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0083")
    rows = select(q.c.iid, q.c.state, q.c.uat_result, q.c.follow, q.c.reverts_id)
    assert query(hub_db, rows) == [(1, "merged", None, {}, None)]
    culprit = query(hub_db, select(q.c.id).where(q.c.iid == 1))[0][0]
    revert = {**row, "iid": 2, "source": "revert", "source_branch": "evo-revert/1", "reverts_id": culprit}
    with live.connect(hub_db) as conn:
        conn.execute(insert(q).values(revert))
        conn.execute(update(q).values(state="reverting", uat_result="failed").where(q.c.iid == 1))
        conn.execute(insert(s).values(project_id=ids["project"], queue_id=culprit))
        for bad in (
            update(q).values(uat_result="maybe").where(q.c.iid == 1),
            update(q).values(reverts_id=None).where(q.c.iid == 2),  # a revert names what it undoes
            update(q).values(reverts_id=culprit).where(q.c.iid == 1),  # and no other row does
            update(q).values(follow=[]).where(q.c.iid == 1),
            insert(s).values(project_id=ids["project"], queue_id=culprit),  # one sample a merge request
            update(s).values(result="faulty"),  # an answer has its time
            update(s).values(result="unsure", answered_at=func.now()),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
        conn.execute(update(s).values(result="faulty", answered_at=func.now(), note="It drops the totals."))
    assert query(hub_db, select(s.c.result, s.c.note)) == [("faulty", "It drops the totals.")]
    # Going back drops the samples, the reverts the hub opened and the columns, and keeps the other rows.
    move_to(hub_db, "0082", down=True)
    assert query(hub_db, SNAPSHOT) == before
    assert query(hub_db, select(q.c.iid, q.c.state)) == [(1, "reverting")]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0083") :]


def test_0084_keeps_one_breaker_a_repo_and_the_notice_merge_paused_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0083")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    q, b, n = t.merge_queue, t.merge_breakers, t.notifications
    row = {"project_id": ids["project"], "repo": "lumen", "source": "label", "target_branch": "dev"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(q).values({**row, "iid": 1, "source_branch": "fix/a", "state": "ready"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0084")
    breaker = {"project_id": ids["project"], "repo": "lumen"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(b).values(breaker))
        assert one(conn, select(b.c.state)) == "armed"
        tripped = {"state": "tripped", "cause": "uat_check", "reason": "the UAT check of !1 failed", "trips": 1}
        conn.execute(update(b).values(tripped_at=func.now(), **tripped))
        conn.execute(update(q).values(state="paused", reason="the breaker of lumen tripped"))
        notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "merge_paused", "title": "Stopped"}
        conn.execute(insert(n).values({**notice, "project_id": ids["project"], "details": {"repo": "lumen"}}))
        conn.execute(insert(n).values({**notice, "notice_kind": "release", "title": "Released"}))  # 0067's kind holds
        for bad in (
            insert(b).values(breaker),  # one breaker a repo
            update(b).values(state="open"),
            update(b).values(cause="weather"),
            update(b).values(reason=None),  # a tripped breaker says why
            update(b).values(tripped_at=None),  # and when
            update(b).values(trips=-1),
            insert(n).values({**notice, "notice_kind": "merge_stopped"}),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
        conn.execute(update(b).values(state="armed", resumed_by=ids["user"], resumed_at=func.now()))
    assert query(hub_db, select(b.c.state, b.c.cause, b.c.trips)) == [("armed", "uat_check", 1)]
    # Going back drops the breakers and the notices, and puts the merge request the breaker paused back in line.
    move_to(hub_db, "0083", down=True)
    assert query(hub_db, SNAPSHOT) == before
    assert query(hub_db, select(q.c.iid, q.c.state, q.c.reason)) == [(1, "ready", None)]
    assert query(hub_db, select(func.count()).select_from(n).where(n.c.notice_kind == "merge_paused")) == [(0,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0084") :]


def test_0085_keeps_tasks_blockers_with_one_side_each_and_a_sprint_activated_at_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0084")
    k = hub_tables.tasks
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        sprint = {"project_id": ids["project"], "created_by": ids["user"], "state": "active"}
        conn.execute(insert(k.sprints).values(name="Sprint 1", **sprint))
        values = {"project_id": ids["project"], "title": "Cancel", "status": "todo", "label": {}}
        values |= {"created_by": ids["user"]}
        first = one(conn, insert(k.items).values(number=1, **values).returning(k.items.c.id))
        second = one(conn, insert(k.items).values(number=2, **values).returning(k.items.c.id))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0085")
    b = k.blockers
    given = {"task_id": first, "created_by": ids["user"], "reason": "needs the API key"}
    with live.connect(hub_db) as conn:
        assert one(conn, select(k.sprints.c.activated_at)) is None  # active before: left empty
        conn.execute(insert(b).values(**given, waiting_user_id=ids["user"]))
        conn.execute(insert(b).values(**given, waiting_task_id=second))
        conn.execute(insert(b).values(**given, waiting_text="the bank"))  # a task has many open blockers
        assert one(conn, select(func.count()).select_from(b).where(b.c.cleared_at.is_(None))) == 3
        for bad in (
            insert(b).values(**given),  # waits on nothing
            insert(b).values(**given, waiting_user_id=ids["user"], waiting_text="the bank"),  # on two things
            insert(b).values(**given, waiting_task_id=first),  # on itself
            insert(b).values(**{**given, "reason": ""}, waiting_text="x"),
            update(b).values(cleared_at=func.now()),  # cleared by nobody
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
        conn.execute(update(b).values(cleared_at=func.now(), cleared_by=ids["user"]))
    # Going back drops the table and the column.
    move_to(hub_db, "0084", down=True)
    assert "tasks_blockers" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0085") :]


def test_0086_keeps_one_send_a_day_and_the_pm_notices_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0085")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0086")
    s, n = plugin_tables(hub_db, "pm_sends").pm_sends, t.notifications
    sent = {"project_id": ids["project"], "day": date(2026, 10, 21), "kind": "digest"}
    notice = {"user_id": ids["user"], "kind": "notice", "title": "Digest", "project_id": ids["project"]}
    with live.connect(hub_db) as conn:
        conn.execute(insert(s).values(sent))
        assert one(conn, select(s.c.key)) == ""
        conn.execute(insert(s).values({**sent, "kind": "escalation", "key": "blocker:1"}))
        conn.execute(insert(s).values({**sent, "kind": "escalation", "key": "decision:1"}))
        conn.execute(insert(s).values({**sent, "day": date(2026, 10, 22)}))
        for kind in ("pm_daily", "pm_escalation", "merge_paused", "release"):
            conn.execute(insert(n).values({**notice, "notice_kind": kind}))
        for bad in (insert(s).values(sent), insert(s).values({**sent, "kind": "weekly", "key": "x"})):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(n).values({**notice, "notice_kind": "pm_weekly"}))
    # Going back drops the table and the two notices, and keeps the other kinds.
    move_to(hub_db, "0085", down=True)
    assert "pm_sends" not in tables(hub_db)
    assert query(hub_db, select(n.c.notice_kind).order_by(n.c.id)) == [("merge_paused",), ("release",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n).where(n.c.notice_kind.in_(("merge_paused", "release"))))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0086") :]


def test_0088_gives_every_task_an_empty_outcome_and_going_back_drops_the_column(hub_db):
    move_to(hub_db, "0087")
    k = hub_tables.tasks
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        values = {"project_id": ids["project"], "title": "Cancel", "status": "todo", "label": {}}
        conn.execute(insert(k.items).values(number=1, created_by=ids["user"], description_md="## Outcome\nx", **values))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0088")
    assert "outcome_md" in columns(hub_db, "tasks_items")
    assert query(hub_db, select(k.items.c.outcome_md)) == [("",)]  # the description is not read
    with live.connect(hub_db) as conn:
        conn.execute(update(k.items).values(outcome_md="Done."))
    move_to(hub_db, "0087", down=True)
    assert "outcome_md" not in columns(hub_db, "tasks_items")
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0088") :]


def test_0089_keeps_one_output_a_file_of_a_run_its_links_and_the_switch_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0088")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _local_run(ids, "s-outputs"))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0089")
    o, k, d, p, e = t.run_outputs, t.run_output_links, t.decisions, t.projects, t.chat_events
    output = {"run_id": run_id, "project_id": ids["project"], "source": "sent", "name": "shot.png"}
    output |= {"media_type": "image/png", "size": 10, "sha256": "b" * 64}
    asked = {"run_id": run_id, "project_id": ids["project"], "category": "question", "question": "Ship it?"}
    with live.connect(hub_db) as conn:
        assert one(conn, select(p.c.output_tool_images)) is True  # on unless an admin turns it off
        output_id = one(conn, insert(o).values(output).returning(o.c.id))
        options = [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]
        decision_id = one(conn, insert(d).values({**asked, "options": options}).returning(d.c.id))
        conn.execute(insert(k).values(output_id=output_id, decision_id=decision_id))
        for bad in (
            insert(o).values(output),  # one output a SHA-256 of a run
            insert(o).values({**output, "sha256": "c" * 64, "source": "screen"}),
            insert(o).values({**output, "sha256": "c" * 64, "name": ""}),
            insert(o).values({**output, "sha256": "C" * 64}),
            insert(o).values({**output, "sha256": "c" * 64, "size": 200 * 1024 * 1024 + 1}),
            insert(o).values({**output, "sha256": "c" * 64, "caption": ""}),
            insert(k).values(output_id=output_id),  # a link names a decision or a message
            insert(k).values(output_id=output_id, decision_id=decision_id),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
        conn.execute(insert(e).values(chat_id=_chat(conn, ids), seq=1, kind="message_changed", body={}))
    # Going back drops the outputs, their links, the switch and the events of 0089's kind.
    move_to(hub_db, "0088", down=True)
    assert query(hub_db, select(func.count()).select_from(e).where(e.c.kind == "message_changed")) == [(0,)]
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0089") :]


def test_0090_takes_the_notice_run_outputs_and_the_notices_members_turned_off_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0089")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0090")
    n, m = t.notifications, t.notification_mutes
    notice = {"user_id": ids["user"], "kind": "notice", "project_id": ids["project"], "title": "Run #1 sent a.png"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(n).values({**notice, "notice_kind": "run_outputs", "details": {"outputs": [1]}}))
        conn.execute(insert(n).values({**notice, "notice_kind": "merge_paused"}))  # 0084's kind holds
        conn.execute(insert(n).values({**notice, "notice_kind": "pm_daily"}))  # and 0086's
        conn.execute(insert(m).values(user_id=ids["user"], notice_kind="run_outputs"))
        for bad in (
            insert(m).values(user_id=ids["user"], notice_kind="run_outputs"),  # one row a member and kind
            insert(m).values(user_id=ids["user"], notice_kind="plan_finished"),  # not a kind a member turns off
            insert(n).values({**notice, "notice_kind": "run_files"}),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
    # Going back drops the notices of 0090's kind and the table.
    move_to(hub_db, "0089", down=True)
    assert query(hub_db, select(func.count()).select_from(n).where(n.c.notice_kind == "run_outputs")) == [(0,)]
    assert query(hub_db, select(func.count()).select_from(n).where(n.c.notice_kind == "merge_paused")) == [(1,)]
    assert query(hub_db, select(func.count()).select_from(n).where(n.c.notice_kind == "pm_daily")) == [(1,)]
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0090") :]


def _chat(conn, ids) -> int:
    """A group chat the seeded user created; its id."""
    chats = hub_tables.chats
    return one(conn, insert(chats).values(title="Release talk", created_by=ids["user"]).returning(chats.c.id))


def test_0091_keeps_the_revisions_of_goals_and_proposals_of_one_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0090")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    proposal = {"project_id": ids["project"], "change": {"set": {}, "unset": []}, "summary": "s", "base_version": 0}
    proposal["proposed_by"] = ids["user"]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0079 knows no goal proposal
        conn.execute(insert(t.builder_proposals).values({**proposal, "kind": "goal"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0091")
    assert columns(hub_db, "goals") == {"id", "project_id", "number", "alias", "revision", "created_at"}
    assert columns(hub_db, "goal_revisions") == {
        "goal_id",
        "revision",
        "statement",
        "metric",
        "deadline",
        "canvas_id",
        "rank",
        "owner_id",
        "status",
        "close_reason",
        "note",
        "created_by",
        "created_at",
    }
    g, r, p, n = t.goals, t.goal_revisions, t.builder_proposals, t.notifications
    goal = {"project_id": ids["project"], "number": 1, "alias": "night-shift", "revision": 1}
    notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "builder_proposal", "title": "Goal"}
    with live.connect(hub_db) as conn:
        goal_id = one(conn, insert(g).values(goal).returning(g.c.id))
        row = {"goal_id": goal_id, "revision": 1, "statement": "Run the approved plans at night", "rank": 1}
        row |= {"owner_id": ids["user"], "status": "active", "created_by": ids["user"]}
        conn.execute(insert(r).values(row))
        metric = {"key": "night.plans_done", "aggregate": "sum", "comparator": ">=", "target": 3}
        closed = {"status": "closed", "close_reason": "achieved", "metric": metric, "note": "three a night"}
        conn.execute(insert(r).values({**row, "revision": 2, **closed}))
        for bad in (
            insert(g).values({**goal, "alias": None}),  # one number a project
            insert(g).values({**goal, "number": 2}),  # one alias a project
            insert(g).values({**goal, "number": 0, "alias": None}),
            insert(g).values({**goal, "number": 3, "alias": "Night Shift"}),
            insert(r).values(row),  # one row per revision of a goal
            insert(r).values({**row, "revision": 0}),
            insert(r).values({**row, "revision": 3, "statement": "  "}),
            insert(r).values({**row, "revision": 3, "statement": "x" * 2001}),
            insert(r).values({**row, "revision": 3, "metric": ["night.plans_done"]}),
            insert(r).values({**row, "revision": 3, "rank": 0}),
            insert(r).values({**row, "revision": 3, "status": "done"}),
            insert(r).values({**row, "revision": 3, "status": "closed"}),  # a closed goal names its reason
            insert(r).values({**row, "revision": 3, "close_reason": "achieved"}),  # and only a closed one does
            insert(r).values({**row, "revision": 3, "status": "closed", "close_reason": "weather"}),
            insert(r).values({**row, "revision": 3, "note": ""}),
            insert(p).values({**proposal, "kind": "secrets"}),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
        conn.execute(insert(p).values({**proposal, "kind": "goal", "target": {"goal": "G-2"}}))
        conn.execute(insert(p).values({**proposal, "kind": "policy"}))
        conn.execute(insert(n).values({**notice, "details": {"proposal": 1, "kind": "goal"}}))
        conn.execute(insert(n).values({**notice, "details": {"proposal": 2, "kind": "policy"}}))
    assert query(hub_db, select(r.c.revision, r.c.status).order_by(r.c.revision)) == [(1, "active"), (2, "closed")]
    # Going back drops the goals, and the proposals of a goal with their notices.
    move_to(hub_db, "0090", down=True)
    assert not {"goals", "goal_revisions"} & tables(hub_db)
    assert query(hub_db, select(p.c.kind)) == [("policy",)]
    assert query(hub_db, select(n.c.details["kind"].as_string())) == [("policy",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n))
        conn.execute(delete(p))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0091") :]


def test_0092_takes_deliveries_and_grants_of_srs_and_tasks_events_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0091")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="loop", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        granted = {"project_id": ids["project"], "plugin_id": plugin_id, "enabled_by": ids["user"]}
        granted |= {"granted_by": ids["user"], "permissions": ["runs:read"]}
        conn.execute(insert(t.project_plugins).values(granted))
        with pytest.raises(errors.CheckViolation):  # 0091 takes neither permission
            conn.execute(update(t.project_plugins).values(permissions=["runs:read", "tasks:read"]))
    delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "contribution": "loop", "payload": {"v": 1}}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # nor either kind
        conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": "tasks.status"}))
    move_to(hub_db, "0092")
    with live.connect(hub_db) as conn:
        conn.execute(update(t.project_plugins).values(permissions=["runs:read", "srs:read", "tasks:read"]))
        for kind in ("srs.version.approved", "tasks.status", "run.state"):
            conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": kind}))
            conn.execute(insert(t.hub_events).values(project_id=ids["project"], kind=kind, payload={"v": 1}))
        for bad in (
            update(t.project_plugins).values(permissions=["tasks:write"]),
            insert(t.plugin_deliveries).values({**delivery, "kind": "tasks.deleted"}),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
    # Going back deletes the deliveries and the hub's events of the two kinds and takes the two permissions back.
    move_to(hub_db, "0091", down=True)
    assert query(hub_db, select(t.plugin_deliveries.c.kind)) == [("run.state",)]
    assert query(hub_db, select(t.hub_events.c.kind)) == [("run.state",)]
    assert query(hub_db, select(t.project_plugins.c.permissions)) == [(["runs:read"],)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0092") :]


def test_0093_keeps_the_loop_of_a_project_its_work_items_and_their_ledger_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0092")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0093")
    assert columns(hub_db, "loop_states") == {
        "project_id",
        "enabled",
        "enabled_at",
        "cursor",
        "breaker",
        "breaker_reason",
        "tripped_at",
        "resumed_by",
        "resumed_at",
        "ticked_at",
        "updated_at",
    }
    s, i, e = hub_tables.loop_states, hub_tables.loop_items, hub_tables.loop_item_events
    item = {"project_id": ids["project"], "kind": "brainstorm", "cycle": "business", "key": "brainstorm:G-1:r1"}
    item |= {"engine": "rules/1", "owner": "@strategist"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(s).values(project_id=ids["project"], enabled=True, enabled_at=func.now(), cursor=7))
        item_id = one(conn, insert(i).values(item).returning(i.c.id))
        conn.execute(insert(e).values(item_id=item_id, kind="created", state="queued"))
        done = {**item, "key": "deliver:p", "kind": "deliver", "cycle": "development", "state": "done"}
        conn.execute(insert(i).values({**done, "finished_at": func.now()}))
        for bad in (
            insert(s).values(project_id=ids["project"]),  # one row a project
            insert(i).values(item),  # one work item a key
            insert(i).values({**item, "key": "x", "kind": "plan"}),
            insert(i).values({**item, "key": "x", "cycle": "development"}),  # a brainstorm is of the business cycle
            insert(i).values({**item, "key": ""}),
            insert(i).values({**item, "key": "k" * 501}),
            insert(i).values({**item, "key": "x", "state": "waiting"}),
            insert(i).values({**item, "key": "x", "reason": "budget"}),  # no budget in loop/1
            insert(i).values({**item, "key": "x", "detail": []}),
            insert(i).values({**item, "key": "x", "attempts": -1}),
            insert(i).values({**item, "key": "x", "state": "done"}),  # a finished one says when
            insert(i).values({**item, "key": "x", "finished_at": func.now()}),  # and only a finished one
            insert(e).values(item_id=item_id, kind="charged", state="queued"),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
    assert query(hub_db, select(i.c.key).order_by(i.c.id)) == [("brainstorm:G-1:r1",), ("deliver:p",)]
    # Going back drops the three tables.
    move_to(hub_db, "0092", down=True)
    assert not pg.LOOP_TABLES & tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0093") :]


def test_downgrade_to_base_removes_everything_and_upgrade_restores_it(hub_db):
    move_to(hub_db, "head")
    pg.migrate_in_steps(hub_db, "base", down=True)
    assert tables(hub_db) == {"alembic_version"}
    functions = select(func.count()).select_from(PG_PROC).where(PG_PROC.c.proname == "hub_reject_update")
    assert query(hub_db, functions) == [(0,)]
    assert pg.migrate_in_steps(hub_db) == ALL
    assert tables(hub_db) == TABLES | {"alembic_version"}


@pytest.fixture
def schema(hub_db):
    """A migrated database and a connection to it as its owner, in autocommit."""
    move_to(hub_db, "head")
    with live.connect(hub_db) as conn:
        yield conn


def one(conn, statement):
    """The first column of the first row ``statement`` returns on ``conn``."""
    return conn.execute(statement).first()[0]


def seed(conn) -> dict:
    """A user, a machine token, the project demo with a memory and its first revision, the skill stop-slop and a line
    of audit, written on ``conn``; their ids."""
    t = hub_tables
    label = {"level": "internal"}
    ids = {"user": one(conn, insert(t.users).values(login="Octo", github_id=1).returning(t.users.c.id))}
    token = insert(t.tokens).values(
        user_id=ids["user"], kind="machine", token_hash="a" * 64, host="mac", expires_at=func.now() + timedelta(days=90)
    )
    ids["token"] = one(conn, token.returning(t.tokens.c.id))
    project = insert(t.projects).values(
        name="demo", levels=["public", "internal"], locations=["any"], default_label=label, created_by=ids["user"]
    )
    ids["project"] = one(conn, project.returning(t.projects.c.id))
    memory = insert(t.memories).values(
        scope="project",
        project_id=ids["project"],
        location="harness",
        name="note.md",
        type="project",
        owner_id=ids["user"],
        label=label,
        body="body text",
        updated_by=ids["user"],
    )
    ids["memory"] = one(conn, memory.returning(t.memories.c.id))
    conn.execute(
        insert(t.memory_revisions).values(
            memory_id=ids["memory"],
            revision=1,
            type="project",
            label=label,
            body="body text",
            deleted=False,
            actor_id=ids["user"],
        )
    )
    skill = insert(t.skills).values(scope="global", name="stop-slop", created_by=ids["user"])
    ids["skill"] = one(conn, skill.returning(t.skills.c.id))
    conn.execute(
        insert(t.audit).values(actor_id=ids["user"], token_id=ids["token"], action="memory.put", target="demo/note.md")
    )
    return ids


DAY = timedelta(days=1)


def _token(ids, **values):
    """A token of the seeded user, valid for a day, with ``values``."""
    return insert(hub_tables.tokens).values({"user_id": ids["user"], "expires_at": func.now() + DAY, **values})


def _memory(ids, **values):
    """A memory of the seeded user in the location harness with an empty label, unless ``values`` say otherwise."""
    user = ids["user"]
    memory = {"location": "harness", "owner_id": user, "label": {}, "body": "x", "updated_by": user}
    return insert(hub_tables.memories).values({**memory, **values})


def _skill_version(ids, **values):
    """Version 1 of the seeded skill stop-slop, with ``values``."""
    version = {"skill_id": ids["skill"], "version": 1, "name": "stop-slop", "published_by": ids["user"]}
    return insert(hub_tables.skill_versions).values({**version, **values})


def _paths(ids, **values):
    """The seeded project's harness paths set to ``values``."""
    return update(hub_tables.projects).values(**values).where(hub_tables.projects.c.id == ids["project"])


@pytest.mark.parametrize(
    "statement, error",
    [
        # identity
        (lambda ids: insert(hub_tables.users).values(login="octo"), errors.UniqueViolation),
        (lambda ids: _token(ids, kind="machine", token_hash="a" * 64, host="pc"), errors.UniqueViolation),
        (
            lambda ids: _memory(ids, scope="project", project_id=ids["project"], name="note.md", type="reference"),
            errors.UniqueViolation,
        ),
        (
            lambda ids: insert(hub_tables.skills).values(scope="global", name="stop-slop", created_by=ids["user"]),
            errors.UniqueViolation,
        ),
        # enum-like columns and formats
        (lambda ids: _token(ids, kind="cli", token_hash="b" * 64, host="pc"), errors.CheckViolation),
        (lambda ids: _token(ids, kind="machine", token_hash="evh_plaintext", host="pc"), errors.CheckViolation),
        (lambda ids: _token(ids, kind="machine", token_hash="c" * 64), errors.CheckViolation),
        (
            lambda ids: insert(hub_tables.grants).values(
                user_id=ids["user"],
                project_id=ids["project"],
                role="owner",
                max_level="internal",
                granted_by=ids["user"],
            ),
            errors.CheckViolation,
        ),
        (lambda ids: _memory(ids, scope="project", name="x.md", type="project"), errors.CheckViolation),
        (
            lambda ids: insert(hub_tables.project_sinks).values(
                project_id=ids["project"], sink_id="s", kind="printer", clearance={"level": "internal"}
            ),
            errors.CheckViolation,
        ),
        (
            lambda ids: _skill_version(ids, sha256="d" * 64, size=10, r2_key="bundles/other"),
            errors.CheckViolation,
        ),
        (
            lambda ids: _skill_version(ids, sha256="d" * 64, size=10485761, r2_key="blobs/sha256/" + "d" * 64),
            errors.CheckViolation,
        ),
        # history is never edited, and keeps its authors
        (lambda ids: update(hub_tables.memory_revisions).values(body="edited"), errors.RestrictViolation),
        (lambda ids: update(hub_tables.audit).values(target="edited"), errors.RestrictViolation),
        (
            lambda ids: delete(hub_tables.users).where(hub_tables.users.c.id == ids["user"]),
            errors.ForeignKeyViolation,
        ),
        (
            lambda ids: delete(hub_tables.projects).where(hub_tables.projects.c.id == ids["project"]),
            errors.ForeignKeyViolation,
        ),
        # a project has one hub sink, and its harness paths all or none (0002)
        (
            lambda ids: insert(hub_tables.project_sinks).values(
                [
                    {"project_id": ids["project"], "sink_id": "hub", "kind": "hub", "clearance": {"level": "internal"}},
                    {"project_id": ids["project"], "sink_id": "hub-2", "kind": "hub", "clearance": {"level": "public"}},
                ]
            ),
            errors.UniqueViolation,
        ),
        (lambda ids: _paths(ids, cluster="demo"), errors.CheckViolation),
        (
            lambda ids: _paths(ids, cluster="Demo Cluster", workspace="~/github", harness_path="demo-harness"),
            errors.CheckViolation,
        ),
        (lambda ids: _paths(ids, cluster="demo", workspace="", harness_path="demo-harness"), errors.CheckViolation),
        (
            lambda ids: insert(hub_tables.project_repos).values(project_id=ids["project"], name="a", path="a\nb"),
            errors.CheckViolation,
        ),
    ],
)
def test_constraints_refuse_bad_rows(schema, statement, error):
    ids = seed(schema)
    with pytest.raises(error):
        schema.execute(statement(ids))


def test_constraints_accept_good_rows(schema):
    ids = seed(schema)
    t, digest, user, project = hub_tables, "e" * 64, ids["user"], ids["project"]
    for statement in (
        # a feedback memory and a personal memory may reuse the name of a shared memory
        _memory(ids, scope="project", project_id=project, name="note.md", type="feedback"),
        _memory(ids, scope="personal", location="notes", name="note.md", type="user"),
        insert(t.tokens).values(user_id=user, kind="web", token_hash=digest, expires_at=func.now() + DAY),
        _skill_version(
            ids,
            sha256=digest,
            size=10485760,
            r2_key=f"blobs/sha256/{digest}",
            source_repo="skills",
            source_commit="abc1234",
        ),
        insert(t.kg_ingests).values(
            project_id=project,
            run_id=UUID("0190f5e0-0000-7000-8000-000000000001"),
            source="git",
            log_sha256=digest,
            log_size=1,
            pushed_by=user,
        ),
        insert(t.plans).values(
            project_id=project,
            plan_id="agent-hub",
            area="active",
            label={},
            body={"id": "agent-hub"},
            digest=f"sha256:{digest}",
            updated_by=user,
        ),
        insert(t.plan_revisions).values(
            project_id=project,
            plan_id="agent-hub",
            revision=1,
            area="active",
            label={},
            body={},
            digest=f"sha256:{digest}",
            actor_id=user,
        ),
        insert(t.grants).values(user_id=user, project_id=project, role="reader", max_level="internal", granted_by=user),
        _paths(ids, cluster="demo", workspace="~/github", harness_path="demo-harness"),
        insert(t.project_repos).values(
            project_id=project, name="app", origin="https://example.org/app.git", default_branch="main", path="app"
        ),
        insert(t.project_sinks).values(project_id=project, sink_id="hub", kind="hub", clearance={"level": "internal"}),
    ):
        schema.execute(statement)
    memories = t.memories
    matching = memories.c.search.bool_op("@@")(func.to_tsquery("simple", "body"))
    assert one(schema, select(func.count()).select_from(memories).where(matching)) == 1
    # a memory's history goes with it
    schema.execute(delete(memories).where(memories.c.id == ids["memory"]))
    assert one(schema, select(func.count()).select_from(t.memory_revisions)) == 0


def test_0100_keeps_the_questions_of_core_plugins_and_question_runs_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0099")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="northwind", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        axes = ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
        profile_id = one(conn, _profile_row(ids, "helpdesk", {axis: {"mode": "all"} for axis in axes}))
        agent_types = t.project_agent_types
        row = {"project_id": ids["project"], "plugin_id": plugin_id, "name": "helpdesk", "profile_id": profile_id}
        row |= {"run_as": ids["user"], "daily_usd": 5.0, "enabled_by": ids["user"]}
        type_id = one(conn, insert(agent_types).values(row).returning(agent_types.c.id))
        task = one(conn, _task_run(ids, type_id))
        delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "kind": "agent.answer", "contribution": "a"}
        delivery["payload"] = {"question_id": 1}
        with pytest.raises(errors.CheckViolation):  # no run of kind question before 0100
            conn.execute(_task_run(ids, type_id, kind="question", branch=None, pulls=null(), repos=null()))
        with pytest.raises(errors.CheckViolation):  # and no event agent.answer
            conn.execute(insert(t.plugin_deliveries).values(delivery))
    move_to(hub_db, "0100")
    q = t.agent_questions
    asked = {"plugin_id": plugin_id, "project_id": ids["project"], "agent_type_id": type_id}
    asked |= {"asker": "Ana", "cleared": {"level": "internal", "location": None, "below": False}}
    with live.connect(hub_db) as conn:
        question = _task_run(ids, type_id, kind="question", branch=None, pulls=null(), repos=[{"repo": "app"}])
        run_id = one(conn, question)
        other = one(conn, _task_run(ids, type_id, kind="question", branch=None, pulls=null(), repos=null()))
        first = one(conn, insert(q).values({**asked, "run_id": run_id, "ref": "m-1"}).returning(q.c.id))
        conn.execute(insert(t.plugin_deliveries).values(delivery))
        for bad in (
            _task_run(ids, None, kind="question", branch=None, pulls=null()),  # a question run names its agent type
            _task_run(ids, type_id, kind="question", request=None, branch=None, pulls=null()),  # and its question
            insert(q).values({**asked, "run_id": other, "ref": "two\nlines"}),
            insert(q).values({**asked, "run_id": other, "ref": "m-2", "asker": "a" * 201}),
            insert(q).values({**asked, "run_id": other, "ref": "m-2", "cleared": ["internal"]}),
            insert(q).values({**asked, "run_id": other, "ref": "m-2", "outcome": "lost", "answered_at": func.now()}),
            insert(q).values({**asked, "run_id": other, "ref": "m-2", "outcome": "done"}),  # answered_at with it
            insert(q).values({**asked, "run_id": other, "ref": "m-2", "answer": "yes"}),  # an answer only when done
            insert(q).values(
                {
                    **asked,
                    "run_id": other,
                    "ref": "m-2",
                    "outcome": "done",
                    "answered_at": func.now(),
                    "answer": "x" * 8001,
                }
            ),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
        with pytest.raises(errors.UniqueViolation):  # a ref once per plugin and project
            conn.execute(insert(q).values({**asked, "run_id": other, "ref": "m-1"}))
        with pytest.raises(errors.UniqueViolation):  # a run answers one question
            conn.execute(insert(q).values({**asked, "run_id": run_id, "ref": "m-3"}))
        done = {"outcome": "done", "answer": "Settings, then Security.", "answered_at": func.now(), "label": {}}
        conn.execute(update(q).where(q.c.id == first).values(done))
    assert query(hub_db, select(q.c.outcome, q.c.answer)) == [("done", "Settings, then Security.")]

    # Going back drops the questions and deletes the question runs and the deliveries of agent.answer; the rest stays.
    move_to(hub_db, "0099", down=True)
    assert "agent_questions" not in tables(hub_db)
    assert query(hub_db, select(t.runs.c.id, t.runs.c.kind)) == [(task, "task")]
    assert query(hub_db, select(func.count()).select_from(t.plugin_deliveries)) == [(0,)]
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # the checks of schema 0099 are back
            conn.execute(insert(t.plugin_deliveries).values(delivery))
    assert migrate(hub_db.dsn).applied == ALL[ALL.index("0100") :]


def test_0104_lets_an_agent_profile_own_env_secrets_and_going_back_is_refused_while_one_does(hub_db):
    move_to(hub_db, "0103")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    s = t.secrets
    mine = {"owner_id": ids["user"], "name": "claude-a", "kind": "env", "env_var": "CLAUDE_CODE_OAUTH_TOKEN"}
    mine |= {"sealed": b"s" * 20, "nonce": b"n" * 12, "key_id": "0123abcd"}
    with live.connect(hub_db) as conn:
        conn.execute(insert(s).values(mine))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0104")
    with live.connect(hub_db) as conn:
        profile = {"project_id": ids["project"], "handle": "auditor", "name": "Auditor", "color": "#475569"}
        profile |= {"permissions": {}, "created_by": ids["user"]}
        pid = conn.execute(insert(t.agent_profiles).values(profile).returning(t.agent_profiles.c.id)).scalar_one()
        agent = {"profile_id": pid, "name": "claude-a", "kind": "env", "env_var": "CLAUDE_CODE_OAUTH_TOKEN"}
        agent |= {"sealed": b"s" * 20, "nonce": b"n" * 12, "key_id": "0123abcd"}
        conn.execute(insert(s).values(agent))  # the member's secret of that name is another row
        assert one(conn, select(func.count()).select_from(s).where(s.c.name == "claude-a")) == 2
        for bad in (
            insert(s).values({**agent, "owner_id": ids["user"]}),  # exactly one owner
            insert(s).values({"name": "orphan", "kind": "env"}),
            insert(s).values({**agent, "kind": "git", "name": "g"}),  # an agent's secret is env
            insert(s).values(agent),  # unique by (profile, name) among the live ones
            insert(s).values({**agent, "profile_id": pid + 1000, "name": "x"}),  # a profile that exists
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)
        gone = {"deleted_at": func.now(), "sealed": None, "nonce": None, "key_id": None}
        conn.execute(update(s).values(gone).where(s.c.profile_id == pid))
        conn.execute(insert(s).values(agent))  # a deleted one frees the name
    with pytest.raises(RuntimeError, match=r"2 secret row\(s\) belong to agent profiles"):
        move_to(hub_db, "0103", down=True)
    with live.connect(hub_db) as conn:
        conn.execute(delete(s).where(s.c.profile_id.is_not(None)))
    move_to(hub_db, "0103", down=True)
    assert query(hub_db, SNAPSHOT) == before
    assert "profile_id" not in columns(hub_db, "secrets")
    assert migrate(hub_db.dsn).applied == ALL[ALL.index("0104") :]


def test_0109_keeps_the_attachments_of_messages_takes_empty_bodies_and_going_back_restores_them(hub_db):
    move_to(hub_db, "0108")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        chat_id = _chat(conn, ids)
        message = {"chat_id": chat_id, "seq": 1, "author_user_id": ids["user"], "body": "", "label": []}
        with pytest.raises(errors.CheckViolation):  # no message without text before 0109
            conn.execute(insert(t.chat_messages).values(message))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0109")
    a, k = t.attachments, t.run_inbox_attachments
    with live.connect(hub_db) as conn:
        inbox_id = one(
            conn, insert(t.run_inbox).values(run_id=run_id, sent_by=ids["user"], body="").returning(t.run_inbox.c.id)
        )
        message_id = one(conn, insert(t.chat_messages).values(message).returning(t.chat_messages.c.id))
        upload = {"uploaded_by": ids["user"], "name": "notes.txt", "media_type": "text/plain", "size": 5}
        upload |= {"sha256": "a" * 64}
        to_run = one(conn, insert(a).values({**upload, "run_id": run_id, "inbox_id": inbox_id}).returning(a.c.id))
        conn.execute(insert(a).values({**upload, "chat_id": chat_id, "chat_message_id": message_id}))
        conn.execute(insert(k).values(inbox_id=inbox_id, attachment_id=to_run))
        for bad in (
            insert(a).values(**upload),  # a run or a chat
            insert(a).values({**upload, "run_id": run_id, "chat_id": chat_id}),  # not both
            insert(a).values({**upload, "chat_id": chat_id, "inbox_id": inbox_id}),  # an inbox row holds a run's file
            insert(a).values({**upload, "run_id": run_id, "chat_message_id": message_id}),  # a message a chat's file
            insert(a).values({**upload, "name": "", "run_id": run_id}),
            insert(a).values({**upload, "sha256": "A" * 64, "run_id": run_id}),
            insert(a).values({**upload, "size": 50 * 1024 * 1024 + 1, "run_id": run_id}),
            insert(k).values(inbox_id=inbox_id, attachment_id=to_run),  # tied once
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
    # Going back gives each empty body a placeholder and drops the files.
    move_to(hub_db, "0108", down=True)
    assert query(hub_db, select(t.run_inbox.c.body)) == [("(files)",)]
    assert query(hub_db, select(t.chat_messages.c.body)) == [("(files)",)]
    assert {"attachments", "run_inbox_attachments"}.isdisjoint(tables(hub_db))
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.run_inbox))
        conn.execute(delete(t.chat_messages))
    assert query(hub_db, SNAPSHOT) == before
    assert migrate(hub_db.dsn).applied == ALL[ALL.index("0109") :]


def test_0117_keeps_browser_identities_and_going_back_records_their_blobs_for_deletion(hub_db):
    move_to(hub_db, "0116")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        worker = one(conn, _worker_row(ids, ids["token"], "box", 2))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0117")
    b = t.browser_identities
    mine = {"project_id": ids["project"], "owner_kind": "member", "owner_id": ids["user"], "name": "northwind"}
    mine |= {"domains": ["northwind.example"], "worker_id": worker, "created_by": ids["user"]}
    saved = {"version": 2, "sha256": "a" * 64, "size": 10, "sealed_key": b"k" * 48, "key_nonce": b"n" * 12}
    saved |= {"key_id": "0123abcd", "chromium_version": "141.0.7390.54"}
    saved |= {"previous_sha256": "b" * 64, "previous_size": 9, "previous_sealed_key": b"k" * 48}
    saved |= {"previous_key_nonce": b"n" * 12, "previous_key_id": "0123abcd"}
    with live.connect(hub_db) as conn:
        first = one(conn, insert(b).values(mine).returning(b.c.id))
        assert conn.execute(select(b.c.status, b.c.version, b.c.sha256).where(b.c.id == first)).one() == (
            "active",
            0,
            None,
        )
        conn.execute(update(b).values(saved).where(b.c.id == first))
        project = {**mine, "owner_kind": "project", "owner_id": None}
        conn.execute(insert(b).values(project))  # the project's identity of that name is another one
        for bad in (
            insert(b).values(mine),  # unique by (project, member, name) among the live ones
            insert(b).values(project),  # unique by (project, name) among the project's live ones
            insert(b).values({**mine, "owner_id": None}),  # a member's has its member
            insert(b).values({**project, "owner_id": ids["user"], "name": "p2"}),  # the project's has none
            insert(b).values({**mine, "name": "Northwind"}),  # the name of a secret
            insert(b).values({**mine, "name": "n2", "domains": []}),  # at least one domain
            insert(b).values({**mine, "name": "n3", "status": "broken"}),
            insert(b).values({**mine, "name": "n4", "version": 1}),  # a saved version has its blob
            insert(b).values({**mine, "name": "n5", **saved, "key_id": None}),  # a version is whole
            insert(b).values({**mine, "name": "n6", **saved, "sha256": "A" * 64}),  # a hash in hex
            insert(b).values({**mine, "name": "n7", **saved, "sha256": None, "size": None, "sealed_key": None}),
            insert(b).values({**mine, "name": "n8", "worker_id": worker + 1000}),  # a worker that exists
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)
        with pytest.raises(errors.CheckViolation):  # a deleted one keeps no key
            conn.execute(update(b).values(deleted_at=func.now()).where(b.c.id == first))
        conn.execute(update(b).values(deleted_at=func.now()).where(b.c.owner_kind == "project"))
        conn.execute(insert(b).values(project))  # a deleted one frees the name
    move_to(hub_db, "0116", down=True)
    assert "browser_identities" not in tables(hub_db)
    deletions = t.blob_deletions
    recorded = select(deletions.c.sha256, deletions.c.size, deletions.c.kind).order_by(deletions.c.sha256)
    assert query(hub_db, recorded) == [("a" * 64, 10, "browser-profile"), ("b" * 64, 9, "browser-profile")]
    with live.connect(hub_db) as conn:
        conn.execute(delete(deletions))
    assert query(hub_db, SNAPSHOT) == before
    assert migrate(hub_db.dsn).applied == ALL[ALL.index("0117") :]


def test_0121_lets_a_run_ask_a_login_decision_and_going_back_deletes_those_with_their_inbox_rows(hub_db):
    move_to(hub_db, "0120")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        with pytest.raises(errors.CheckViolation):  # no login category before 0121
            conn.execute(_decision_row(ids, run_id, "wait-helper").values(category="login"))
    move_to(hub_db, "0121")
    with live.connect(hub_db) as conn:
        login = one(conn, _decision_row(ids, run_id, "wait-helper").values(category="login"))
        scope = one(conn, _decision_row(ids, run_id, "wait-helper"))
        for decision_id in (login, scope):
            conn.execute(
                insert(t.run_inbox).values(run_id=run_id, sent_by=ids["user"], body="A.", decision_id=decision_id)
            )

    move_to(hub_db, "0120", down=True)
    assert query(hub_db, select(t.decisions.c.id, t.decisions.c.category)) == [(scope, "scope")]
    assert query(hub_db, select(t.run_inbox.c.decision_id)) == [(scope,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0121") :]


def test_0124_crm_keeps_one_contact_a_login_and_going_back_drops_the_tables(hub_db):
    move_to(hub_db, "0123")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0124")
    t = plugin_tables(hub_db, "crm_contacts", "crm_touchpoints", "crm_stage_history")
    contact = {"project_id": ids["project"], "login": "octocat", "profile_url": "https://github.com/octocat"}
    contact |= {"source": "issue"}
    with live.connect(hub_db) as conn:
        contact_id = one(conn, insert(t.crm_contacts).values(contact).returning(t.crm_contacts.c.id))
        assert one(conn, select(t.crm_contacts.c.stage)) == "lead"
        touch = {"contact_id": contact_id, "kind": "issue", "ref": "issue#1", "happened_at": func.now()}
        conn.execute(insert(t.crm_touchpoints).values(touch))
        conn.execute(insert(t.crm_touchpoints).values({**touch, "kind": "note", "ref": "n", "note": "asked about CI"}))
        conn.execute(insert(t.crm_stage_history).values(contact_id=contact_id, stage="lead", reached_at=func.now()))
        for bad in (
            insert(t.crm_contacts).values(contact),  # one contact a login
            insert(t.crm_contacts).values({**contact, "login": "Octo"}),  # lower case alone
            insert(t.crm_contacts).values({**contact, "login": "other", "source": "email"}),
            insert(t.crm_contacts).values({**contact, "login": "other", "stage": "customer"}),
            insert(t.crm_touchpoints).values(touch),  # once a kind and reference
            insert(t.crm_touchpoints).values({**touch, "ref": "issue#2", "note": "a note on an issue"}),
            insert(t.crm_touchpoints).values({**touch, "kind": "note", "ref": "n2"}),  # a note has text
            insert(t.crm_stage_history).values(contact_id=contact_id, stage="lead", reached_at=func.now()),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
    with live.connect(hub_db) as conn:  # the contact takes its touchpoints and history with it
        conn.execute(delete(t.crm_contacts).where(t.crm_contacts.c.id == contact_id))
        assert one(conn, select(func.count()).select_from(t.crm_touchpoints)) == 0
        assert one(conn, select(func.count()).select_from(t.crm_stage_history)) == 0
    move_to(hub_db, "0123", down=True)
    assert not {name for name in tables(hub_db) if name.startswith("crm_")}
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0124") :]


def test_0125_marketing_keeps_the_registry_rules_in_the_database_and_going_back_drops_the_tables(hub_db):
    move_to(hub_db, "0124")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0125")
    t = plugin_tables(hub_db, "marketing_channels", "marketing_posts", "marketing_metrics", "marketing_denylist")
    account = {"project_id": ids["project"], "channel": "x", "account": "evo_agents", "account_kind": "project"}
    personal = {**account, "channel": "tiktok", "account": "me", "account_kind": "personal", "owner_id": ids["user"]}
    with live.connect(hub_db) as conn:
        channel_id = one(conn, insert(t.marketing_channels).values(account).returning(t.marketing_channels.c.id))
        assert one(conn, select(t.marketing_channels.c.mode)) == "draft_only"  # the default is the safe one
        conn.execute(insert(t.marketing_channels).values({**personal, "mode": "autonomous"}))  # tiktok may
        post = {"project_id": ids["project"], "channel_id": channel_id, "channel": "x", "account": "a", "body": "hi"}
        post_id = one(conn, insert(t.marketing_posts).values(post).returning(t.marketing_posts.c.id))
        conn.execute(insert(t.marketing_metrics).values(post_id=post_id, span="24h", metric="likes", value=3))
        for bad in (
            insert(t.marketing_channels).values(account),  # one row for each account
            insert(t.marketing_channels).values({**account, "account": "b", "channel": "mastodon"}),
            insert(t.marketing_channels).values({**account, "account": "b", "mode": "robot"}),
            insert(t.marketing_channels).values({**personal, "account": "b", "owner_id": None}),  # an owner
            insert(t.marketing_channels).values({**personal, "account": "b", "channel": "x", "mode": "autonomous"}),
            insert(t.marketing_channels).values({**account, "account": "b", "channel": "facebook_profile"}),
            insert(t.marketing_channels).values(
                {**account, "account": "b", "channel": "hackernews", "mode": "autonomous"}
            ),
            insert(t.marketing_posts).values({**post, "state": "sent"}),
            insert(t.marketing_posts).values({**post, "body": ""}),
            insert(t.marketing_metrics).values(post_id=post_id, span="24h", metric="likes", value=4),
            insert(t.marketing_denylist).values(project_id=ids["project"], kind="name", value="x"),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(bad)
    with live.connect(hub_db) as conn:  # a channel takes its posts and their metrics with it
        conn.execute(delete(t.marketing_channels).where(t.marketing_channels.c.id == channel_id))
        assert one(conn, select(func.count()).select_from(t.marketing_posts)) == 0
        assert one(conn, select(func.count()).select_from(t.marketing_metrics)) == 0
    move_to(hub_db, "0124", down=True)
    assert not {name for name in tables(hub_db) if name.startswith("marketing_")}
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0125") :]


def test_0126_marketing_browser_adds_the_queue_states_and_the_session_and_going_back_makes_drafts(hub_db):
    move_to(hub_db, "0125")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    t = plugin_tables(hub_db, "marketing_channels", "marketing_posts")
    account = {"project_id": ids["project"], "channel": "viblo", "account": "evo", "account_kind": "project"}
    with live.connect(hub_db) as conn:
        channel_id = one(conn, insert(t.marketing_channels).values(account).returning(t.marketing_channels.c.id))
        post = {"project_id": ids["project"], "channel_id": channel_id, "channel": "viblo", "account": "evo"}
        post = {**post, "body": "hi"}
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(t.marketing_posts).values({**post, "state": "queued"}))  # not a state yet
    move_to(hub_db, "0126")
    t = plugin_tables(hub_db, "marketing_channels", "marketing_posts")
    with live.connect(hub_db) as conn:
        assert one(conn, select(t.marketing_channels.c.session_state)) == "none"  # the safe default
        for state in ("queued", "posting"):
            conn.execute(insert(t.marketing_posts).values({**post, "state": state, "screenshot": b"png"}))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(t.marketing_channels).values({**account, "account": "b", "session_state": "maybe"}))
    move_to(hub_db, "0125", down=True)
    with live.connect(hub_db) as conn:
        found = conn.execute(select(t.marketing_posts.c.state, t.marketing_posts.c.reason)).all()
        assert [row.state for row in found] == ["draft", "draft"]
        assert all("browser adapter" in row.reason for row in found)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0126") :]


def test_0130_curator_probes_keep_a_task_and_a_verify_and_going_back_drops_the_table(hub_db):
    move_to(hub_db, "0129")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0130")
    t = hub_tables
    label = {"level": "internal"}
    with live.connect(hub_db) as conn:
        run_id = one(conn, _author_run(ids))
        proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "harness", "kind": "docs"}
        proposal |= {
            "title": "Say where the tests live",
            "summary": "s",
            "paths": [],
            "tier": 1,
            "tier_reasons": ["a docs change"],
        }
        proposal |= {
            "evidence": [{"text": "e"}],
            "evidence_count": 1,
            "draft": {},
            "fingerprint": "f" * 64,
            "label": label,
        }
        proposal_id = one(conn, insert(t.proposals).values(proposal).returning(t.proposals.c.id))
        probe = {"project_id": ids["project"], "proposal_id": proposal_id, "repo": "demo", "task": "Add a test"}
        probe |= {"verify": "pytest -q tests/test_x.py", "source": "proposal", "label": label}
        probe_id = one(conn, insert(t.curator_probes).values(probe).returning(t.curator_probes.c.id))
        assert one(conn, select(t.curator_probes.c.state).where(t.curator_probes.c.id == probe_id)) == "active"
        assert one(conn, select(t.curator_probes.c.base_sha)) is None  # the tip of the default branch
        for bad in (
            {**probe, "state": "paused"},
            {**probe, "source": "someone"},
            {**probe, "verify": ""},
            {**probe, "verify": "x" * 2001},
            {**probe, "task": ""},
            {**probe, "base_sha": "main"},
            {**probe, "proposal_id": None},  # a probe belongs to a proposal or a change
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t.curator_probes).values(bad))
    with live.connect(hub_db) as conn:  # a proposal takes its probe with it
        conn.execute(delete(t.proposals).where(t.proposals.c.id == proposal_id))
        assert one(conn, select(func.count()).select_from(t.curator_probes)) == 0
    move_to(hub_db, "0129", down=True)
    assert "curator_probes" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0130") :]


def test_0132_notices_take_the_weekly_probe_report_and_going_back_deletes_those_notices(hub_db):
    move_to(hub_db, "0131")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    n = hub_tables.notifications
    notice = {"user_id": ids["user"], "kind": "notice", "title": "Probe report", "project_id": ids["project"]}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(n).values({**notice, "notice_kind": "curator_probe_report"}))
    move_to(hub_db, "0132")
    with live.connect(hub_db) as conn:
        for kind in ("curator_probe_report", "browser_needs_login", "release"):
            conn.execute(insert(n).values({**notice, "notice_kind": kind}))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(n).values({**notice, "notice_kind": "curator_probe_weekly"}))
    # Going back deletes the reports and keeps the other kinds.
    move_to(hub_db, "0131", down=True)
    assert query(hub_db, select(n.c.notice_kind).order_by(n.c.id)) == [("browser_needs_login",), ("release",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n).where(n.c.notice_kind.in_(("browser_needs_login", "release"))))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0132") :]


def test_0133_fix_proposals_one_open_per_change_findings_and_replacement_probes_name_theirs(hub_db):
    move_to(hub_db, "0132")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0133")
    t = hub_tables
    label = {"level": "internal"}
    with live.connect(hub_db) as conn:
        run_id = one(conn, _author_run(ids))
        proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "corrections", "kind": "docs"}
        proposal |= {"title": "Say where the tests live", "paths": [], "tier": 1, "tier_reasons": ["docs"]}
        proposal |= {"evidence": [], "evidence_count": 1, "draft": {}, "fingerprint": "f" * 64, "label": label}
        merged = one(conn, insert(t.proposals).values(proposal).returning(t.proposals.c.id))
        change = {"project_id": ids["project"], "proposal_id": merged, "tier": 1, "state": "open"}
        change_id = one(conn, insert(t.curator_changes).values(change).returning(t.curator_changes.c.id))
        fix = {**proposal, "title": "Turn the rule into a hook", "fix_of": change_id}
        first = one(conn, insert(t.proposals).values(fix).returning(t.proposals.c.id))
        with pytest.raises(errors.UniqueViolation):  # one open fix proposal per change
            conn.execute(insert(t.proposals).values({**fix, "title": "Add a check"}))
    with live.connect(hub_db) as conn:
        answered = {"state": "rejected", "answered_by": ids["user"], "answered_at": func.now()}
        conn.execute(update(t.proposals).values(answered).where(t.proposals.c.id == first))
        conn.execute(insert(t.proposals).values(fix))  # once the first is answered, another may open
        finding = {"project_id": ids["project"], "run_id": run_id, "lens": "corrections", "severity": "medium"}
        finding |= {
            "title": "No hook can check it",
            "evidence": [{"kind": "probe"}],
            "label": label,
            "fix_of": change_id,
        }
        conn.execute(insert(t.findings).values(finding))
        probe = {"project_id": ids["project"], "change_id": change_id, "repo": "demo", "task": "Add a test"}
        probe |= {"verify": "pytest -q tests/test_x.py", "source": "review", "label": label}
        old = one(conn, insert(t.curator_probes).values({**probe, "state": "retired"}).returning(t.curator_probes.c.id))
        conn.execute(insert(t.curator_probes).values({**probe, "replaces": old}))
        assert one(conn, select(func.count()).where(t.curator_probes.c.replaces == old)) == 1
    move_to(hub_db, "0132", down=True)
    assert "fix_of" not in columns(hub_db, "proposals") and "fix_of" not in columns(hub_db, "findings")
    assert "replaces" not in columns(hub_db, "curator_probes")
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.findings))
        conn.execute(delete(t.proposals))
        conn.execute(delete(t.runs).where(t.runs.c.id == run_id))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0133") :]


def test_0134_keeps_the_revisions_of_problems_the_problem_of_a_goal_and_proposals_of_one_and_going_back_drops_them(
    hub_db,
):
    move_to(hub_db, "0133")
    t = hub_tables
    p, r, g, gr, b, n = t.problems, t.problem_revisions, t.goals, t.goal_revisions, t.builder_proposals, t.notifications
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    proposal = {"project_id": ids["project"], "change": {"set": {}, "unset": []}, "summary": "s", "base_version": 0}
    proposal["proposed_by"] = ids["user"]
    goal_row = {"revision": 1, "statement": "Fewer empty searches", "rank": 1, "owner_id": ids["user"]}
    goal_row |= {"status": "active", "created_by": ids["user"]}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # 0091 knows no problem proposal
            conn.execute(insert(b).values({**proposal, "kind": "problem"}))
        goal_id = one(conn, insert(g).values(project_id=ids["project"], number=1, revision=1).returning(g.c.id))
        conn.execute(insert(gr).values({**goal_row, "goal_id": goal_id}))  # a goal of 0133: it answers no problem
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0134")
    assert columns(hub_db, "problems") == {"id", "project_id", "number", "revision", "created_at"}
    assert columns(hub_db, "problem_revisions") == {
        "problem_id",
        "revision",
        "statement",
        "who",
        "when",
        "workaround",
        "metric",
        "rank",
        "owner_id",
        "status",
        "close_reason",
        "note",
        "created_by",
        "created_at",
    }
    assert "problem_id" in columns(hub_db, "goal_revisions")
    assert query(hub_db, select(gr.c.problem_id)) == [(None,)]  # the goal of 0133 answers none
    texts = {"statement": "Searches find nothing", "who": "shoppers", "when": "a brand has two names"}
    row = {**texts, "workaround": "they ask support", "revision": 1, "rank": 1, "owner_id": ids["user"]}
    row |= {"status": "open", "created_by": ids["user"]}
    with live.connect(hub_db) as conn:
        problem_id = one(conn, insert(p).values(project_id=ids["project"], number=1, revision=1).returning(p.c.id))
        row["problem_id"] = problem_id
        conn.execute(insert(r).values(row))
        metric = {"key": "search.zero_rate", "aggregate": "p50"}
        dropped = {"status": "dropped", "close_reason": "the search reads synonyms", "metric": metric, "note": "gone"}
        conn.execute(insert(r).values({**row, "revision": 2, **dropped}))
        conn.execute(insert(r).values({**row, "revision": 3, "status": "solved", "close_reason": "synonyms"}))
        for bad in (
            insert(p).values(project_id=ids["project"], number=1, revision=1),  # one number a project
            insert(p).values(project_id=ids["project"], number=0, revision=1),
            insert(r).values(row),  # one row per revision of a problem
            insert(r).values({**row, "revision": 0}),
            insert(r).values({**row, "revision": 4, "statement": "  "}),
            insert(r).values({**row, "revision": 4, "who": ""}),
            insert(r).values({**row, "revision": 4, "when": " "}),
            insert(r).values({**row, "revision": 4, "workaround": "x" * 2001}),
            insert(r).values({**row, "revision": 4, "metric": ["search.zero_rate"]}),
            insert(r).values({**row, "revision": 4, "rank": 0}),
            insert(r).values({**row, "revision": 4, "status": "closed", "close_reason": "x"}),
            insert(r).values({**row, "revision": 4, "status": "dropped"}),  # a closed problem names its reason
            insert(r).values({**row, "revision": 4, "close_reason": "x"}),  # and only a closed one does
            insert(r).values({**row, "revision": 4, "status": "solved", "close_reason": " "}),
            insert(r).values({**row, "revision": 4, "note": ""}),
            insert(gr).values({**goal_row, "goal_id": goal_id, "revision": 2, "problem_id": problem_id + 99}),
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)
        conn.execute(insert(gr).values({**goal_row, "goal_id": goal_id, "revision": 2, "problem_id": problem_id}))
        with pytest.raises(errors.ForeignKeyViolation):  # a problem a goal names is never deleted under it
            conn.execute(delete(p).where(p.c.id == problem_id))
        conn.execute(insert(b).values({**proposal, "kind": "problem", "target": {"problem": "P-2"}}))
        conn.execute(insert(b).values({**proposal, "kind": "goal"}))
        notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "builder_proposal", "title": "Problem"}
        conn.execute(insert(n).values({**notice, "details": {"proposal": 1, "kind": "problem"}}))
        conn.execute(insert(n).values({**notice, "details": {"proposal": 2, "kind": "goal"}}))
        # a project's goals and problems go with it in one statement: the goal's key waits for the statement's end
        lumen = one(
            conn,
            insert(t.projects)
            .values(name="lumen", levels=["internal"], locations=["any"], default_label={"level": "internal"})
            .values(created_by=ids["user"])
            .returning(t.projects.c.id),
        )
        lumen_problem = one(conn, insert(p).values(project_id=lumen, number=1, revision=1).returning(p.c.id))
        conn.execute(insert(r).values({**row, "problem_id": lumen_problem}))
        lumen_goal = one(conn, insert(g).values(project_id=lumen, number=1, revision=1).returning(g.c.id))
        conn.execute(insert(gr).values({**goal_row, "goal_id": lumen_goal, "problem_id": lumen_problem}))
        conn.execute(delete(t.projects).where(t.projects.c.id == lumen))
    assert query(hub_db, select(r.c.revision, r.c.status).order_by(r.c.revision)) == [
        (1, "open"),
        (2, "dropped"),
        (3, "solved"),
    ]
    assert query(hub_db, select(gr.c.revision, gr.c.problem_id).order_by(gr.c.revision)) == [
        (1, None),
        (2, problem_id),
    ]
    # Going back drops the problems and the problem of a goal, and the proposals of a problem with their notices.
    move_to(hub_db, "0133", down=True)
    assert not {"problems", "problem_revisions"} & tables(hub_db)
    assert "problem_id" not in columns(hub_db, "goal_revisions")
    assert query(hub_db, select(b.c.kind)) == [("goal",)]
    assert query(hub_db, select(n.c.details["kind"].as_string())) == [("goal",)]
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0134") :]


def test_0135_keeps_the_problems_a_claim_links_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0135")
    k = hub_tables.canvas
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "cell": "problem", "text": "Shops run out of milk", "label": {}, **owner}
        conn.execute(insert(k.claims).values(number=1, **claim))  # links no problem by default
        conn.execute(insert(k.claims).values(number=2, problems=["P-1", "P-3"], use_cases=["UC ORD-1"], **claim))
        with pytest.raises(errors.CheckViolation):  # at most 20, as of each link of 0078
            conn.execute(insert(k.claims).values(number=3, problems=[f"P-{n}" for n in range(1, 22)], **claim))
    held = select(k.claims.c.number, k.claims.c.problems, k.claims.c.use_cases).order_by(k.claims.c.number)
    assert query(hub_db, held) == [(1, [], []), (2, ["P-1", "P-3"], ["UC ORD-1"])]
    move_to(hub_db, "0134", down=True)
    assert "problems" not in columns(hub_db, "canvas_claims")
    assert {"use_cases", "signal_keys"} <= columns(hub_db, "canvas_claims")
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # the check of 0078 is back
        conn.execute(insert(k.claims).values(number=4, use_cases=[f"UC ORD-{n}" for n in range(21)], **claim))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0135") :]


def test_0136_keeps_the_problem_of_a_work_item_and_the_kind_discover_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0135")
    t = hub_tables
    i, e = t.loop_items, t.loop_item_events
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        item = {"project_id": ids["project"], "kind": "brainstorm", "cycle": "business", "key": "brainstorm:G-1:r1"}
        item |= {"engine": "rules/1", "owner": "@strategist"}
        conn.execute(insert(i).values(item))  # a work item of rules/1, before any problem
        with pytest.raises(errors.CheckViolation):  # 0123 knows no discover
            conn.execute(insert(i).values({**item, "key": "discover:c:CL-1:b1", "kind": "discover"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0136")
    assert "problem_id" in columns(hub_db, "loop_items")
    assert query(hub_db, select(i.c.key, i.c.problem_id)) == [("brainstorm:G-1:r1", None)]
    texts = {"statement": "Shops run out of milk", "who": "shop owners", "when": "before a delivery"}
    row = {**texts, "workaround": "they buy it retail", "revision": 1, "rank": 1, "owner_id": ids["user"]}
    row |= {"status": "open", "created_by": ids["user"]}
    p = t.problems
    with live.connect(hub_db) as conn:
        problem_id = one(conn, insert(p).values(project_id=ids["project"], number=1, revision=1).returning(p.c.id))
        conn.execute(insert(t.problem_revisions).values({**row, "problem_id": problem_id}))
        found = {**item, "key": "discover:c:CL-1:b1", "kind": "discover", "engine": "rules/2", "problem_id": problem_id}
        found_id = one(conn, insert(i).values(found).returning(i.c.id))
        conn.execute(insert(e).values(item_id=found_id, kind="created", state="queued"))
        built = {**found, "key": "build:claim:c:CL-2:b1", "kind": "build", "cycle": "development", "owner": None}
        conn.execute(insert(i).values(built))
        for bad in (
            insert(i).values({**found, "key": "x", "cycle": "development"}),  # a discover is of the business cycle
            insert(i).values({**found, "key": "y", "problem_id": problem_id + 99}),
        ):
            with pytest.raises((errors.CheckViolation, errors.ForeignKeyViolation)):
                conn.execute(bad)
        # a problem deleted under a work item leaves it, its link cleared
        conn.execute(delete(t.problem_revisions).where(t.problem_revisions.c.problem_id == problem_id))
        conn.execute(delete(p).where(p.c.id == problem_id))
    held = select(i.c.key, i.c.kind, i.c.problem_id).order_by(i.c.id)
    assert query(hub_db, held) == [
        ("brainstorm:G-1:r1", "brainstorm", None),
        ("discover:c:CL-1:b1", "discover", None),
        ("build:claim:c:CL-2:b1", "build", None),
    ]
    # going back deletes the discover with its ledger and drops the column; the rest stays
    move_to(hub_db, "0135", down=True)
    assert "problem_id" not in columns(hub_db, "loop_items")
    assert query(hub_db, select(i.c.key).order_by(i.c.id)) == [("brainstorm:G-1:r1",), ("build:claim:c:CL-2:b1",)]
    assert query(hub_db, select(func.count()).select_from(e)) == [(0,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # the check of 0123 is back
        conn.execute(insert(i).values({**item, "key": "discover:c:CL-3:b1", "kind": "discover"}))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0136") :]


def test_0137_keeps_the_evidence_of_a_problem_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0136")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0137")
    t = hub_tables
    e = t.problem_evidence
    assert "problem_evidence" in tables(hub_db)
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        texts = {"statement": "Shops run out of milk", "who": "shop owners", "when": "before a delivery"}
        row = {**texts, "workaround": "they buy it retail", "revision": 1, "rank": 1, "owner_id": ids["user"]}
        row |= {"status": "open", "created_by": ids["user"]}
        p = t.problems
        problem_id = one(conn, insert(p).values(project_id=ids["project"], number=1, revision=1).returning(p.c.id))
        conn.execute(insert(t.problem_revisions).values({**row, "problem_id": problem_id}))
        line = {
            "problem_id": problem_id,
            "number": 1,
            "source_kind": "email",
            "source_uri": "mailto:a@northwind.example",
        }
        line |= {"excerpt": "We ring the depot.", "signal": "workaround", "label": "internal", "added_by": ids["user"]}
        conn.execute(insert(e).values(line))
        for bad in (
            {**line, "number": 2, "label": "personal"},
            {**line, "number": 3, "excerpt": "x" * 301},
            {**line, "number": 4, "signal": "rumour"},
            {**line, "number": 5, "source_kind": "tweet"},
            {**line, "number": 1},
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(insert(e).values(bad))
    move_to(hub_db, "0136", down=True)
    assert "problem_evidence" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0137") :]


def test_0138_keeps_the_intakes_of_a_project_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0137")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0138")
    n = hub_tables.intakes
    assert "intakes" in tables(hub_db)
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        row = {"project_id": ids["project"], "number": 1, "requested_by": ids["user"], "sources": []}
        conn.execute(insert(n).values(row))
        done = {"result": {}, "outcome": {}, "put_by": ids["user"], "done_at": func.now(), "status": "done"}
        conn.execute(insert(n).values({**row, "number": 2, **done}))
        for bad in (
            {**row, "number": 3, "status": "stuck"},
            {**row, "number": 0},
            {**row, "number": 4, "sources": {}},
            {**row, "number": 5, "note": "x" * 1001},
            {**row, "number": 6, "status": "done"},  # done without its result
            {**row, "number": 7, **{k: v for k, v in done.items() if k != "status"}},  # a result while open
            {**row, "number": 1},
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(insert(n).values(bad))
    move_to(hub_db, "0137", down=True)
    assert "intakes" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0138") :]


def test_0141_keeps_the_dismissed_review_items_of_a_project_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0140")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0141")
    d = hub_tables.kg_review_dismissals
    assert "kg_review_dismissals" in tables(hub_db)
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        row = {
            "project_id": ids["project"],
            "fingerprint": "r:0123456789abcdef",
            "rule": "possible_duplicate",
            "reason": "two names of one thing, on purpose",
            "dismissed_by": ids["user"],
        }
        conn.execute(insert(d).values(row))
        conn.execute(insert(d).values({**row, "fingerprint": "r:fedcba9876543210", "rule": "bulk_noise"}))
        for bad in (
            {**row, "fingerprint": "r:1", "rule": "whatever"},
            {**row, "fingerprint": "r:2", "reason": "   "},
            {**row, "fingerprint": "r:3", "reason": "x" * 1001},
            {**row, "fingerprint": ""},
            row,  # one dismissal per item of a project
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(insert(d).values(bad))
    move_to(hub_db, "0140", down=True)
    assert "kg_review_dismissals" not in tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0141") :]


def test_0143_keeps_the_opportunities_of_a_project_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0142")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0143")
    t = hub_tables
    assert pg.OPPORTUNITY_TABLES <= set(tables(hub_db))
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        o = t.opportunities
        made = insert(o).values(project_id=ids["project"], number=1, revision=1).returning(o.c.id)
        opportunity_id = one(conn, made)
        texts = {"statement": "Sell to the depot", "beneficiary": "shops", "leverage": "an open door"}
        row = {**texts, "revision": 1, "rank": 1, "owner_id": ids["user"], "status": "open"}
        row |= {"created_by": ids["user"], "opportunity_id": opportunity_id}
        conn.execute(insert(t.opportunity_revisions).values(row))
        for bad in (
            {**row, "revision": 2, "status": "won"},
            {**row, "revision": 2, "status": "missed"},  # closed without its reason
            {**row, "revision": 2, "close_reason": "late"},  # a reason while open
            {**row, "revision": 2, "statement": ""},
            {**row, "revision": 2, "rank": 0},
            {**row, "revision": 2, "metric": []},
            {**row, "revision": 1},
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(insert(t.opportunity_revisions).values(bad))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(o).values(project_id=ids["project"], number=1, revision=1))
    move_to(hub_db, "0142", down=True)
    assert not pg.OPPORTUNITY_TABLES & set(tables(hub_db))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0143") :]


def test_0142_keeps_the_kg_decisions_of_a_project_with_their_history_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0141")
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0142")
    d, e = hub_tables.kg_decisions, hub_tables.kg_decision_events
    assert {"kg_decisions", "kg_decision_events"} <= tables(hub_db)
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        project = ids["project"]
        node = {"project_id": project, "kind": "deprecate", "state": "active", "src": "app:file:a.py"}
        first = conn.execute(insert(d).values({**node, "number": 1}).returning(d.c.id)).scalar_one()
        conn.execute(insert(d).values({**node, "number": 2, "rel": "calls", "dst": "app:file:b.py"}))
        conn.execute(insert(d).values({**node, "number": 3, "kind": "merge", "dst": "app:file:b.py"}))
        conn.execute(insert(d).values({**node, "number": 4, "kind": "link", "rel": "implements", "dst": "usecase:X"}))
        for bad in (
            {**node, "number": 5, "kind": "rename"},
            {**node, "number": 5, "state": "orphan"},  # an orphan is worked out when read, never stored
            {**node, "number": 5, "rel": "calls"},  # an edge needs both rel and dst
            {**node, "number": 5, "kind": "merge"},  # a merge names two nodes
            {**node, "number": 5, "kind": "merge", "dst": "app:file:a.py"},  # two different ones
            {**node, "number": 5, "kind": "link", "dst": "app:file:b.py"},  # a link names its relation
            {**node, "number": 5, "src": ""},
            {**node, "number": 0},
            {**node, "number": 1},  # one decision per number of a project
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(insert(d).values(bad))
        event = {"project_id": project, "rev": 1, "decision_id": first, "action": "decide", "actor_id": ids["user"]}
        conn.execute(insert(e).values({**event, "reason": "replaced by b.py"}))
        for bad in (
            {**event, "rev": 2, "action": "approve", "reason": "x"},
            {**event, "rev": 2, "reason": "   "},
            {**event, "rev": 2, "reason": "x" * 1001},
            {**event, "reason": "again"},  # one event per revision of a project
        ):
            with pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
                conn.execute(insert(e).values(bad))
    move_to(hub_db, "0141", down=True)
    assert not {"kg_decisions", "kg_decision_events"} & tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0142") :]


def test_0144_notices_take_the_opportunity_window_and_going_back_deletes_those_notices(hub_db):
    move_to(hub_db, "0143")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    n = hub_tables.notifications
    notice = {"user_id": ids["user"], "kind": "notice", "title": "Window", "project_id": ids["project"]}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(n).values({**notice, "notice_kind": "opportunity_window"}))
    move_to(hub_db, "0144")
    with live.connect(hub_db) as conn:
        for kind in ("opportunity_window", "curator_probe_report", "release"):
            conn.execute(insert(n).values({**notice, "notice_kind": kind}))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(n).values({**notice, "notice_kind": "opportunity_closing"}))
    # Going back deletes the reminders and keeps the other kinds.
    move_to(hub_db, "0143", down=True)
    assert query(hub_db, select(n.c.notice_kind).order_by(n.c.id)) == [("curator_probe_report",), ("release",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n).where(n.c.notice_kind.in_(("curator_probe_report", "release"))))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0144") :]


def test_0145_keeps_the_opportunities_a_claim_links_the_answer_of_a_goal_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0144")
    t = hub_tables
    k, o, g, gr = t.canvas, t.opportunities, t.goals, t.goal_revisions
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        owner = {"project_id": ids["project"], "created_by": ids["user"]}
        canvas = one(
            conn,
            insert(k.canvases).values(slug="northwind", name="Northwind", label={}, **owner).returning(k.canvases.c.id),
        )
        claim = {"canvas_id": canvas, "cell": "problem", "text": "Shops run out of milk", "label": {}, **owner}
        conn.execute(insert(k.claims).values(number=1, problems=["P-1"], **claim))
    assert "opportunity_id" not in columns(hub_db, "goal_revisions")
    assert "opportunity_id" not in columns(hub_db, "loop_items")
    move_to(hub_db, "0145")
    assert "opportunities" in columns(hub_db, "canvas_claims")
    assert "opportunity_id" in columns(hub_db, "goal_revisions")
    assert "opportunity_id" in columns(hub_db, "loop_items")
    assert query(hub_db, select(k.claims.c.opportunities)) == [([],)]  # a claim of 0144 links none
    goal_row = {"revision": 1, "statement": "Win the depot", "rank": 1, "owner_id": ids["user"]}
    goal_row |= {"status": "active", "created_by": ids["user"]}
    with live.connect(hub_db) as conn:
        conn.execute(insert(k.claims).values(number=2, opportunities=["O-1", "O-2"], **claim))
        with pytest.raises(errors.CheckViolation):  # at most 20 of each link
            conn.execute(insert(k.claims).values(number=3, opportunities=[f"O-{n}" for n in range(1, 22)], **claim))
    with live.connect(hub_db) as conn:
        opportunity_id = one(conn, insert(o).values(project_id=ids["project"], number=1, revision=1).returning(o.c.id))
        problem_id = one(
            conn, insert(t.problems).values(project_id=ids["project"], number=1, revision=1).returning(t.problems.c.id)
        )
        goal_id = one(conn, insert(g).values(project_id=ids["project"], number=1, revision=1).returning(g.c.id))
        conn.execute(insert(gr).values({**goal_row, "goal_id": goal_id, "opportunity_id": opportunity_id}))
        with pytest.raises(errors.CheckViolation):  # a goal answers a problem or an opportunity, not both
            conn.execute(
                insert(gr).values(
                    {**goal_row, "goal_id": goal_id, "revision": 2, "opportunity_id": opportunity_id}
                    | {"problem_id": problem_id}
                )
            )
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(insert(gr).values({**goal_row, "goal_id": goal_id, "revision": 2, "opportunity_id": 9999}))
    with live.connect(hub_db) as conn:
        conn.execute(delete(gr).where(gr.c.opportunity_id.is_not(None)))
        conn.execute(delete(k.claims).where(k.claims.c.number > 1))
    move_to(hub_db, "0144", down=True)
    assert "opportunities" not in columns(hub_db, "canvas_claims")
    assert "opportunity_id" not in columns(hub_db, "goal_revisions")
    assert "opportunity_id" not in columns(hub_db, "loop_items")
    held = select(k.claims.c.number, k.claims.c.problems)
    assert query(hub_db, held) == [(1, ["P-1"])]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0145") :]


def test_0146_adds_the_browser_install_of_a_worker_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0145")
    workers = hub_tables.workers
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(
            conn, _token(ids, kind="worker", token_hash="5" * 64, host="vps").returning(hub_tables.tokens.c.id)
        )
        worker = one(conn, _worker_row(ids, token_id, "vps", 1))
    move_to(hub_db, "0146")
    added = {
        "browser_install_requested_at",
        "browser_install_ended_at",
        "browser_install_outcome",
        "browser_install_reason",
    }
    assert added <= columns(hub_db, "workers")
    shown = select(*(workers.c[name] for name in sorted(added))).where(workers.c.id == worker)
    assert query(hub_db, shown) == [(None, None, None, None)]
    asked, ended = {"browser_install_requested_at": func.now()}, {"browser_install_ended_at": func.now()}
    bad_requests = (
        ended | {"browser_install_outcome": "installed"},  # an end without a request
        asked | ended,  # an end without an outcome
        asked | {"browser_install_outcome": "installed"},  # an outcome without an end
        asked | ended | {"browser_install_outcome": "current"},
        asked | {"browser_install_reason": "why"},  # a reason without an outcome
    )
    with live.connect(hub_db) as conn:
        for bad in bad_requests:
            with pytest.raises(errors.CheckViolation):
                conn.execute(update(workers).values(**bad).where(workers.c.id == worker))
        conn.execute(update(workers).values(**asked).where(workers.c.id == worker))
        done = ended | {"browser_install_outcome": "failed", "browser_install_reason": "npx is not on PATH"}
        conn.execute(update(workers).values(**done).where(workers.c.id == worker))
    found = select(workers.c.browser_install_outcome, workers.c.browser_install_reason)
    assert query(hub_db, found) == [("failed", "npx is not on PATH")]
    move_to(hub_db, "0145", down=True)
    assert not added & columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0146") :]


def test_0147_turns_canvas_srs_and_tasks_into_features_and_going_back_restores_the_project_plugins(hub_db):
    move_to(hub_db, "0146")
    t = hub_tables
    plugins, pp, settings = t.plugins, t.project_plugins, t.hub_settings
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        user = ids["user"]
        lumen = insert(t.projects).values(
            name="lumen", levels=["internal"], locations=["any"], default_label={"level": "internal"}, created_by=user
        )
        ids["lumen"] = one(conn, lumen.returning(t.projects.c.id))
        plugin = {
            name: one(conn, insert(plugins).values(name=name, publisher="evo-agents").returning(plugins.c.id))
            for name in ("canvas", "srs", "tasks", "northwind")
        }
        grants = {"canvas": ["runs:read", "signals:read"], "srs": ["notifications:send"], "northwind": ["plans:read"]}
        for name, permissions in grants.items():
            values = {"project_id": ids["project"], "plugin_id": plugin[name], "permissions": permissions}
            conn.execute(insert(pp).values(values | {"enabled_by": user, "granted_by": user}))
        conn.execute(
            insert(pp).values(
                project_id=ids["lumen"], plugin_id=plugin["tasks"], permissions=[], enabled_by=user, granted_by=user
            )
        )
        layer = {"kind": "features", "project_id": ids["project"], "changed_by": user}
        conn.execute(insert(settings).values(layer | {"version": 1, "values": {"chats": False}}))
    old_columns = [name for name in sorted(pp.c.keys()) if name != "records_level"]  # 0169 adds it
    before = query(hub_db, select(*(pp.c[name] for name in old_columns)).order_by(pp.c.project_id, pp.c.plugin_id))
    move_to(hub_db, "0147")
    assert {"retired_project_plugins"} <= tables(hub_db) and "builtin" in columns(hub_db, "plugins")
    builtin = select(plugins.c.name).where(plugins.c.builtin).order_by(plugins.c.name)
    assert query(hub_db, builtin) == [("canvas",), ("srs",), ("tasks",)]
    left = select(pp.c.plugin_id, pp.c.permissions)
    assert query(hub_db, left) == [(plugin["northwind"], ["plans:read"])]  # a plugin of the store stays a plugin
    features = (
        select(settings.c.project_id, settings.c.version, settings.c["values"], settings.c.changed_by)
        .where(settings.c.kind == "features")
        .order_by(settings.c.project_id, settings.c.version)
    )
    assert query(hub_db, features) == [
        (ids["project"], 1, {"chats": False}, user),
        (ids["project"], 2, {"chats": False, "canvas": True, "srs": True}, user),  # its values, and the features on
        (ids["lumen"], 1, {"tasks": True}, user),
    ]
    retired = t.retired_project_plugins
    kept = select(retired.c.project_id, retired.c.plugin_id, retired.c.permissions, retired.c.settings_version)
    assert sorted(query(hub_db, kept)) == sorted(
        [
            (ids["project"], plugin["canvas"], ["runs:read", "signals:read"], 2),
            (ids["project"], plugin["srs"], ["notifications:send"], 2),
            (ids["lumen"], plugin["tasks"], [], 1),
        ]
    )
    with live.connect(hub_db) as conn:  # a later version on top of the one 0147 wrote
        conn.execute(insert(settings).values(layer | {"version": 3, "values": {"chats": True, "canvas": True}}))
    move_to(hub_db, "0146", down=True)
    assert "retired_project_plugins" not in tables(hub_db) and "builtin" not in columns(hub_db, "plugins")
    after = query(hub_db, select(*(pp.c[name] for name in old_columns)).order_by(pp.c.project_id, pp.c.plugin_id))
    assert after == before  # each row back with the permissions it had
    assert query(hub_db, select(settings.c.project_id, settings.c.version, settings.c["values"])) == [
        (ids["project"], 1, {"chats": False}),
        (ids["project"], 3, {"chats": True}),  # 0146 knows no feature canvas
    ]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0147") :]


def test_0148_adds_worker_pools_and_their_join_tokens_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0147")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(conn, _token(ids, kind="worker", token_hash="7" * 64, host="vps").returning(t.tokens.c.id))
        worker = one(conn, _worker_row(ids, token_id, "vps", 1))
    move_to(hub_db, "0148")
    assert pg.POOL_TABLES <= tables(hub_db)
    assert "pool_id" in columns(hub_db, "workers")
    assert query(hub_db, select(t.workers.c.pool_id).where(t.workers.c.id == worker)) == [(None,)]
    pools, tokens = t.worker_pools, t.worker_join_tokens
    with live.connect(hub_db) as conn:
        pool = one(conn, insert(pools).values(owner_id=ids["user"], name="CI").returning(pools.c.id))
        conn.execute(insert(t.worker_pool_projects).values(pool_id=pool, project_id=ids["project"]))
        made = {"pool_id": pool, "created_by": ids["user"], "expires_at": func.now() + DAY, "max_uses": 2}
        join_token = one(conn, insert(tokens).values(token_hash="8" * 64, **made).returning(tokens.c.id))
        conn.execute(update(t.workers).values(pool_id=pool).where(t.workers.c.id == worker))
    defaults = select(pools.c.slots, pools.c.labels, pools.c.taints, pools.c.accepted_findings, pools.c.reap_after_days)
    assert query(hub_db, defaults) == [(1, [], [], [], 7)]
    assert query(hub_db, select(tokens.c.uses, tokens.c.revoked_at)) == [(0, None)]
    bad_pools = ({"name": "ci"}, {"name": "x", "slots": 17}, {"name": "y", "reap_after_days": 0})
    bad_pools += ({"name": "z", "reap_after_days": 91}, {"name": ""})
    for bad in bad_pools:
        with live.connect(hub_db) as conn, pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
            conn.execute(insert(pools).values(owner_id=ids["user"], **bad))
    bad_tokens = (
        {"token_hash": "8" * 64},  # one hash, one token
        {"token_hash": "9" * 64, "max_uses": 101},
        {"token_hash": "9" * 64, "max_uses": 0},
        {"token_hash": "9" * 64, "uses": 3},  # more uses than it takes
        {"token_hash": "9" * 64, "expires_at": func.now() - DAY},
    )
    for bad in bad_tokens:
        with live.connect(hub_db) as conn, pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
            conn.execute(insert(tokens).values({**made, **bad}))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):  # not deleted under its nodes
        conn.execute(delete(pools).where(pools.c.id == pool))
    assert query(hub_db, select(tokens.c.id)) == [(join_token,)]
    move_to(hub_db, "0147", down=True)
    assert not pg.POOL_TABLES & tables(hub_db)
    assert "pool_id" not in columns(hub_db, "workers")
    assert query(hub_db, select(t.workers.c.name)) == [("vps",)]  # the node stays a worker, without its pool
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0148") :]


def test_0149_adds_worker_taints_and_run_selectors_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0148")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token_id = one(conn, _token(ids, kind="worker", token_hash="7" * 64, host="vps").returning(t.tokens.c.id))
        worker = one(conn, _worker_row(ids, token_id, "vps", 1))
        run_id = one(conn, _author_run(ids))
    move_to(hub_db, "0149")
    assert "taints" in columns(hub_db, "workers")
    assert {"selector", "tolerations"} <= columns(hub_db, "runs")
    # what was there before places as before: no taint, no selector
    assert query(hub_db, select(t.workers.c.taints).where(t.workers.c.id == worker)) == [([],)]
    assert query(hub_db, select(t.runs.c.selector, t.runs.c.tolerations).where(t.runs.c.id == run_id)) == [([], [])]
    move_to(hub_db, "0148", down=True)
    assert "taints" not in columns(hub_db, "workers")
    assert not {"selector", "tolerations"} & columns(hub_db, "runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0149") :]


def test_0151_keeps_provider_accounts_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0150")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0151")
    s, p = hub_tables.secrets, hub_tables.provider_accounts
    key = {"sealed": b"x" * 32, "nonce": b"n" * 12, "key_id": "0123abcd"}
    made = insert(s).values(owner_id=ids["user"], name="openrouter-main", kind="provider", **key).returning(s.c.id)
    endpoint = {"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1", "api_format": "openai"}
    with live.connect(hub_db) as conn:
        secret_id = one(conn, made)
        conn.execute(insert(p).values(secret_id=secret_id, **endpoint, models=["a/b"]))
    bad_rows = (
        endpoint | {"api_format": "soap"},
        endpoint | {"base_url": "http://openrouter.ai/api/v1"},
        endpoint | {"models": {"a": 1}},
    )
    for number, bad in enumerate(bad_rows):
        other = insert(s).values(owner_id=ids["user"], name=f"bad-{number}", kind="provider", **key)
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            new_id = one(conn, other.returning(s.c.id))
            conn.execute(insert(p).values(secret_id=new_id, **bad))
    assert query(hub_db, select(p.c.provider, p.c.models)) == [("openrouter", ["a/b"])]
    move_to(hub_db, "0150", down=True)
    assert "provider_accounts" not in tables(hub_db)
    assert query(hub_db, select(func.count()).select_from(s).where(s.c.kind == "provider")) == [(0,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0151") :]


def test_0152_takes_gateway_leases_and_runs_and_going_back_refuses_while_one_is_recorded(hub_db):
    move_to(hub_db, "0151")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0152")
    run = {
        "project_id": ids["project"],
        "kind": "judge",
        "dispatched_by": ids["user"],
        "dispatched_via": "machine",
        "requested_runtime": "claude-code",
        "runtime": "claude-code",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": 600,
        "repos": [{"repo": "lumen", "branch": "plan/report"}],
        "gateway_provider": "openrouter",
    }
    cl = t.credential_leases
    key = {"provider": "gateway", "target": "openrouter/auto", "external_id": "key-1", "worker_id": None}
    sealed = {"sealed_value": b"x" * 32, "nonce": b"n" * 12, "key_id": "0123abcd", "token_hash": b"h" * 32}
    with live.connect(hub_db) as conn:
        worker_id = one(conn, _worker_row(ids, ids["token"], "mac-mini", 1))
        run_id = one(conn, insert(t.runs).values(run).returning(t.runs.c.id))
        key["worker_id"] = worker_id
        made = insert(cl).values(run_id=run_id, **key, **sealed, expires_at=func.now() + timedelta(hours=1))
        conn.execute(made)
    for bad in (
        {"gateway_provider": "Open Router"},  # runs_gateway_provider_check
    ):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(insert(t.runs).values(run | bad))
    for bad in (
        sealed | {"token_hash": b"short"},  # a SHA-256
        {"token_hash": b"h" * 32, "provider": "secret"},  # a token is a gateway lease's alone
    ):
        row = {"run_id": run_id, **key, **bad, "expires_at": func.now() + timedelta(hours=1)}
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(insert(cl).values(row))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(insert(cl).values(run_id=run_id, **key, **sealed, expires_at=func.now() + timedelta(hours=1)))
    with pytest.raises(Exception, match="a run of a gateway model or a gateway lease is recorded"):
        move_to(hub_db, "0151", down=True)
    with live.connect(hub_db) as conn:
        conn.execute(delete(cl).where(cl.c.run_id == run_id))
        conn.execute(update(t.runs).values(gateway_provider=None).where(t.runs.c.id == run_id))
    move_to(hub_db, "0151", down=True)
    assert "token_hash" not in columns(hub_db, "credential_leases") and "gateway_provider" not in columns(
        hub_db, "runs"
    )
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0152") :]


def test_0153_notices_take_the_kinds_of_core_plugins_and_going_back_deletes_those_notices(hub_db):
    move_to(hub_db, "0152")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    n = hub_tables.notifications
    notice = {"user_id": ids["user"], "kind": "notice", "title": "Overdue", "project_id": ids["project"]}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(n).values({**notice, "notice_kind": "northwind_ledger_overdue"}))
    move_to(hub_db, "0153")
    with live.connect(hub_db) as conn:
        for kind in ("northwind_ledger_overdue", "lumen_relay_due", "release", "pm_daily"):
            conn.execute(insert(n).values({**notice, "notice_kind": kind}))
        for wrong in ("Northwind_overdue", "overdue", "northwind-ledger_overdue", "_overdue", "northwind_"):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(n).values({**notice, "notice_kind": wrong}))
    # Going back deletes the notices of the plugins' kinds and keeps the hub's.
    move_to(hub_db, "0152", down=True)
    kinds = query(hub_db, select(n.c.notice_kind).order_by(n.c.id))
    assert kinds == [("release",), ("pm_daily",)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(n).values({**notice, "notice_kind": "northwind_ledger_overdue"}))
    with live.connect(hub_db) as conn:
        conn.execute(delete(n))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0153") :]


def test_0154_adds_the_market_sources_publishers_and_install_requests_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0153")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0154")
    assert pg.MARKET_TABLES <= tables(hub_db)
    t = hub_tables
    sources, publishers, requests = t.market_sources, t.plugin_publishers, t.market_install_requests
    signer = "sigstore:lumen-labs/lumen-notes/.github/workflows/ci.yml"
    with live.connect(hub_db) as conn:
        builtin = one(conn, insert(sources).values(repo="northwind/market", builtin=True).returning(sources.c.id))
        added = one(
            conn, insert(sources).values(repo="lumen-labs/market", added_by=ids["user"]).returning(sources.c.id)
        )
        row = conn.execute(select(sources).where(sources.c.id == builtin)).mappings().one()
        assert (row["ref"], row["path"], row["releases"], row["index"]) == ("main", "market.json", {}, None)
        conn.execute(insert(publishers).values(publisher="lumen", signer=signer, added_by=ids["user"]))
        request = {
            "project_id": ids["project"],
            "source_id": added,
            "plugin": "lumen-notes",
            "requested_by": ids["user"],
        }
        conn.execute(insert(requests).values(request))
    bad = (
        (sources, {"repo": "northwind", "added_by": ids["user"]}),  # not OWNER/REPO
        (sources, {"repo": "northwind/other"}),  # neither the default market nor added by someone
        (sources, {"repo": "northwind/second", "builtin": True}),  # a second default market
        (sources, {"repo": "lumen-labs/market", "added_by": ids["user"]}),  # the same index twice
        (publishers, {"publisher": "Lumen", "signer": signer, "added_by": ids["user"]}),
        (publishers, {"publisher": "lumen", "signer": "github:lumen", "added_by": ids["user"]}),
        (publishers, {"publisher": "lumen", "signer": signer, "added_by": ids["user"]}),  # trusted already
        (publishers, {"publisher": "acme", "signer": signer, "added_by": ids["user"], "removed_at": func.now()}),
        (requests, request),  # a second open request
        (requests, {**request, "plugin": "Lumen"}),
        (requests, {**request, "plugin": "other", "state": "installed"}),  # decided by nobody
        (
            requests,
            {**request, "plugin": "other", "state": "merged", "decided_by": ids["user"], "decided_at": func.now()},
        ),
    )
    for target, values in bad:
        with live.connect(hub_db) as conn, pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
            conn.execute(insert(target).values(values))
    with live.connect(hub_db) as conn:
        decided = {"state": "installed", "decided_by": ids["user"], "decided_at": func.now()}
        conn.execute(update(requests).values(decided))
        conn.execute(insert(requests).values(request))  # a new request once the first is decided
        gone = {"removed_by": ids["user"], "removed_at": func.now()}
        conn.execute(update(publishers).values(gone))
        conn.execute(insert(publishers).values(publisher="lumen", signer=signer, added_by=ids["user"]))
        conn.execute(delete(sources).where(sources.c.id == added))  # its requests go with it
        assert query(hub_db, select(func.count()).select_from(requests)) == [(0,)]
    move_to(hub_db, "0153", down=True)
    assert not pg.MARKET_TABLES & tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0154") :]


def test_0155_keeps_the_recommended_reason_reversible_undo_and_decision_evidence_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0154")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        before = one(conn, _decision_row(ids, run_id, "wait-helper"))
    move_to(hub_db, "0155")
    added = {"recommended_reason", "reversible", "undo", "evidence"}
    assert added <= columns(hub_db, "decisions")
    d = t.decisions
    shown = select(d.c.recommended_reason, d.c.reversible, d.c.undo, d.c.evidence).where(d.c.id == before)
    assert query(hub_db, shown) == [(None, None, None, None)], "a decision made before carries none of them"
    recommended = [{"key": "a", "label": "A", "recommended": True}, {"key": "b", "label": "B"}]
    full = {"options": recommended, "recommended_reason": "A is cheaper.", "reversible": True, "undo": "Revert it."}
    full |= {"evidence": ["run:12", "P-3/E-2", "https://example.org/x"]}
    with live.connect(hub_db) as conn:
        kept = one(conn, _decision_row(ids, run_id, "wait-helper").values(**full))
        one(conn, _decision_row(ids, run_id, "wait-helper").values(reversible=False))
        for bad in (
            {"recommended_reason": "A is cheaper."},  # a reason without a recommended option
            {**full, "recommended_reason": ""},
            {**full, "recommended_reason": "x" * 501},
            {**full, "undo": "Revert it.", "reversible": False},  # how to undo what cannot be undone
            {**full, "undo": "Revert it.", "reversible": None},
            {**full, "undo": "x" * 501},
            {**full, "evidence": []},
            {**full, "evidence": [f"run:{n}" for n in range(1, 22)]},
            {**full, "evidence": ["run:1", 2]},
            {**full, "evidence": [""]},
            {**full, "evidence": {"ref": "run:1"}},
            {**full, "evidence": "run:1"},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(_decision_row(ids, run_id, "wait-helper").values(**bad))
    found = select(d.c.recommended_reason, d.c.reversible, d.c.undo, d.c.evidence).where(d.c.id == kept)
    assert query(hub_db, found) == [("A is cheaper.", True, "Revert it.", full["evidence"])]
    move_to(hub_db, "0154", down=True)
    assert not added & columns(hub_db, "decisions")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0155") :]


def test_0156_keeps_push_devices_their_deliveries_and_preferences_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0155")
    t = hub_tables
    n, dl = t.notifications, t.notification_deliveries
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        token = one(conn, _token(ids, kind="machine", token_hash="6" * 64, host="phone").returning(t.tokens.c.id))
        stored = insert(n).values(user_id=ids["user"], kind="notice", notice_kind="plan_finished", title="Done")
        notification = one(conn, stored.returning(n.c.id))
        one(conn, insert(dl).values(notification_id=notification).returning(dl.c.id))  # the web's
    move_to(hub_db, "0156")
    added = {"push_devices", "notification_preferences"}
    assert added <= tables(hub_db) and "device_id" in columns(hub_db, "notification_deliveries")
    d, p, c = t.push_devices, t.notification_preferences, t.notification_channels
    endpoint = "https://fcm.googleapis.com/fcm/send/a"
    device = {"user_id": ids["user"], "token_id": token, "kind": "webpush", "params": {"p256dh": "k", "auth": "a"}}
    with live.connect(hub_db) as conn:
        first = one(conn, insert(d).values(**device, address=endpoint).returning(d.c.id))
        second = one(conn, insert(d).values(**device, address=endpoint + "b", label="Phone").returning(d.c.id))
        one(conn, insert(d).values({**device, "kind": "apns", "address": endpoint}).returning(d.c.id))  # another kind
        for device_id in (first, second):
            one(conn, insert(dl).values(notification_id=notification, device_id=device_id).returning(dl.c.id))
        channel = one(conn, insert(c).values(user_id=ids["user"], kind="fake").returning(c.c.id))
        one(conn, insert(dl).values(notification_id=notification, channel_id=channel).returning(dl.c.id))
        conn.execute(insert(p).values(user_id=ids["user"], hide_details=True))
        for bad in (
            {"kind": "mail", "address": "x"},
            {"address": ""},
            {"address": "x" * 2049},
            {"address": "y", "label": ""},
            {"address": "y", "label": "x" * 101},
            {"address": "y", "params": ["p256dh"]},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(d).values({**device, **bad}))
        with pytest.raises(errors.UniqueViolation):  # an address of a kind is one device
            conn.execute(insert(d).values(**device, address=endpoint))
        with pytest.raises(errors.UniqueViolation):  # one delivery a device
            conn.execute(insert(dl).values(notification_id=notification, device_id=first))
        with pytest.raises(errors.UniqueViolation):  # one delivery on the web
            conn.execute(insert(dl).values(notification_id=notification))
        with pytest.raises(errors.CheckViolation):  # a channel or a device, not both
            conn.execute(insert(dl).values(notification_id=notification, channel_id=channel, device_id=second))
        conn.execute(delete(d).where(d.c.id == first))  # its deliveries go with it
    count = select(func.count()).select_from(dl)
    assert query(hub_db, count) == [(3,)]
    assert query(hub_db, select(p.c.hide_details)) == [(True,)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.tokens).where(t.tokens.c.id == token))  # a token's devices go with it
    assert query(hub_db, select(func.count()).select_from(d)) == [(0,)]
    assert query(hub_db, count) == [(2,)]
    move_to(hub_db, "0155", down=True)
    assert not added & tables(hub_db) and "device_id" not in columns(hub_db, "notification_deliveries")
    assert query(hub_db, count) == [(2,)]  # the web's and the channel's stay
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0156") :]


def test_0157_keeps_the_tiers_quiet_hours_time_zone_and_summary_time_of_a_member_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0156")
    t = hub_tables
    p = t.notification_preferences
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(insert(p).values(user_id=ids["user"], hide_details=True))
    move_to(hub_db, "0157")
    added = {"tiers", "quiet_start", "quiet_end", "time_zone", "digest_at"}
    assert added <= columns(hub_db, "notification_preferences")
    shown = select(p.c.hide_details, p.c.tiers, p.c.quiet_start, p.c.quiet_end, p.c.time_zone, p.c.digest_at)
    assert query(hub_db, shown) == [(True, {}, None, None, None, None)], "a member's row of 0156 gets the defaults"
    chosen = {
        "tiers": {"decision": "off", "plan_finished": "interrupt", "run_failed": "brief"},
        "quiet_start": "22:00",
        "quiet_end": "07:00",
        "time_zone": "Asia/Tokyo",
        "digest_at": "08:15",
    }
    with live.connect(hub_db) as conn:
        conn.execute(update(p).values(**chosen).where(p.c.user_id == ids["user"]))
        for bad in (
            {"tiers": {"decision": "loud"}},
            {"tiers": {"decision": 1}},
            {"tiers": {"": "off"}},
            {"tiers": {"Decision": "off"}},
            {"tiers": {"x" * 65: "off"}},
            {"tiers": ["decision"]},
            {"quiet_start": None},  # quiet hours are both ends or neither
            {"quiet_end": "22:00"},  # and end at another time than they start
            {"quiet_start": "24:00"},
            {"quiet_end": "7:00"},
            {"time_zone": ""},
            {"time_zone": "x" * 65},
            {"digest_at": "8:15"},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(update(p).values(**bad).where(p.c.user_id == ids["user"]))
        conn.execute(update(p).values(quiet_start=None, quiet_end=None, time_zone=None, digest_at=None))
    assert query(hub_db, select(p.c.tiers, p.c.quiet_start)) == [(chosen["tiers"], None)]
    move_to(hub_db, "0156", down=True)
    assert not added & columns(hub_db, "notification_preferences")
    assert query(hub_db, select(p.c.hide_details)) == [(True,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0157") :]


def test_0158_keeps_the_seen_mark_and_summary_day_of_a_member_takes_the_notice_today_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0157")
    t = hub_tables
    n = t.notifications
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    notice = {"user_id": ids["user"], "kind": "notice", "title": "Today on the hub"}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(n).values({**notice, "notice_kind": "today"}))
    move_to(hub_db, "0158")
    assert "today_marks" in tables(hub_db)
    assert columns(hub_db, "today_marks") == {"user_id", "seen_at", "digest_on", "updated_at"}
    m = t.today_marks
    with live.connect(hub_db) as conn:
        conn.execute(insert(m).values(user_id=ids["user"], seen_at=func.now(), digest_on=date(2026, 10, 25)))
        with pytest.raises(errors.UniqueViolation):  # one row a member
            conn.execute(insert(m).values(user_id=ids["user"]))
        # today beside the hub's other kinds and a core plugin's kind, which 0153 lets through by its shape
        for kind in ("today", "opportunity_window", "release", "northwind_ledger_overdue"):
            conn.execute(insert(n).values({**notice, "notice_kind": kind}))
        for bad in ("summary", "Today"):  # no kind of the hub's and no plugin's name: no "_", or not lower-case
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(n).values({**notice, "notice_kind": bad}))
    assert query(hub_db, select(m.c.digest_on)) == [(date(2026, 10, 25),)]
    # Going back deletes the summary pushes and the marks, keeps the other notices and the check of 0153.
    move_to(hub_db, "0157", down=True)
    assert "today_marks" not in tables(hub_db)
    kinds = select(n.c.notice_kind).order_by(n.c.id)
    assert query(hub_db, kinds) == [("opportunity_window",), ("release",), ("northwind_ledger_overdue",)]
    with live.connect(hub_db) as conn:
        conn.execute(insert(n).values({**notice, "notice_kind": "northwind_ledger_paid"}))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(n).values({**notice, "notice_kind": "today"}))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0158") :]


def test_0159_adds_the_hub_identity_and_the_tables_of_paid_plugins_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0158")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0159")
    assert pg.SELLER_TABLES <= tables(hub_db)
    t = hub_tables
    identity, listings, bundles, orders = t.hub_identity, t.market_listings, t.market_bundles, t.market_orders
    payouts, purchases = t.market_payouts, t.market_purchases
    hub = "hub_" + "a" * 32
    signer = "sigstore:northwind/ledger/.github/workflows/ci.yml"
    with live.connect(hub_db) as conn:
        conn.execute(insert(identity).values(hub_id=hub))
        listing = {"plugin": "northwind-ledger", "publisher": "northwind", "signer": signer, "owner_id": ids["user"]}
        listing_id = one(conn, insert(listings).values({**listing, "usd_per_hub_month": 49.5}).returning(listings.c.id))
        assert query(hub_db, select(listings.c.state)) == [("draft",)]
        bundle = {
            "listing_id": listing_id,
            "version": "1.0.0",
            "sha256": "b" * 64,
            "size": 10,
            "signature": {"kind": "sigstore"},
            "signed_by": "x",
            "uploaded_by": ids["user"],
        }
        conn.execute(insert(bundles).values(bundle))
        order = {
            "number": "ORD-2026-0001",
            "listing_id": listing_id,
            "buyer_hub": hub,
            "buyer_name": "Ada",
            "buyer_email": "ada@example.com",
            "months": 2,
            "usd_per_month": 49.5,
            "usd_total": 99,
            "secret_hash": "c" * 64,
        }
        conn.execute(insert(orders).values(order))
        licence = {
            "license_id": "lic_" + "d" * 16,
            "valid_from": date(2026, 10, 25),
            "valid_until": date(2026, 12, 25),
            "key_id": "ed25519:" + "e" * 16,
            "token": "x.y",
        }
        paid = {"state": "paid", "invoice": "INV-1", "closed_by": ids["user"], "closed_at": func.now()}
        conn.execute(update(orders).values(**paid, **licence, issued_at=func.now()))
        payout = {"month": date(2026, 10, 1), "publisher": "northwind", "paid_by": ids["user"]}
        conn.execute(insert(payouts).values({**payout, "gross_usd": 99, "publisher_usd": 79.2, "platform_usd": 19.8}))
        purchase = {
            "seller": "northwind",
            "seller_url": "https://licenses.northwind.test",
            "plugin": "northwind-ledger",
            "publisher": "northwind",
            "signer": signer,
            "number": "ORD-2026-0001",
            "months": 2,
            "usd_total": 99,
            "secret": {"ciphertext": "x"},
            "placed_by": ids["user"],
        }
        conn.execute(insert(purchases).values(purchase))
    bad = (
        (identity, {"hub_id": hub}),  # a second identity
        (identity, {"singleton": False, "hub_id": hub}),
        (listings, {**listing, "plugin": "other", "usd_per_hub_month": 0}),
        (listings, {**listing, "usd_per_hub_month": 5}),  # listed twice
        (listings, {**listing, "plugin": "other", "usd_per_hub_month": 5, "state": "sold"}),
        (bundles, bundle),  # the same version twice
        (bundles, {**bundle, "version": "2.0", "sha256": "b" * 64}),
        (orders, {**order, "number": "ORD-2026-0002", "months": 37}),
        (orders, {**order, "number": "ORD-2026-0002", "buyer_hub": "hub_1"}),
        (orders, {**order, "number": "2026-0002"}),
        (orders, order),  # the same number twice
        (orders, {**order, "number": "ORD-2026-0002", **paid}),  # paid without a licence
        (orders, {**order, "number": "ORD-2026-0002", "state": "cancelled"}),  # closed by nobody
        (orders, {**order, "number": "ORD-2026-0002", "license_id": "lic_" + "f" * 16}),  # a licence in part
        (payouts, {**payout, "month": date(2026, 10, 2), "gross_usd": 1, "publisher_usd": 1, "platform_usd": 0}),
        (payouts, {**payout, "month": date(2026, 9, 1), "gross_usd": 2, "publisher_usd": 1, "platform_usd": 0}),
        (payouts, {**payout, "gross_usd": 1, "publisher_usd": 1, "platform_usd": 0}),  # the month paid out already
        (purchases, purchase),  # the same order twice
        (purchases, {**purchase, "number": "ORD-2026-0002", "state": "paid"}),  # paid without a licence
    )
    for target, values in bad:
        with live.connect(hub_db) as conn, pytest.raises((errors.CheckViolation, errors.UniqueViolation)):
            conn.execute(insert(target).values(values))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(delete(listings))  # a listing with orders stays
    move_to(hub_db, "0158", down=True)
    assert not pg.SELLER_TABLES & tables(hub_db)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0159") :]


def test_0160_takes_proposals_of_a_plugin_its_install_and_its_listing_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0159")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    proposal = {"project_id": ids["project"], "change": {"set": {}, "unset": []}, "summary": "s", "base_version": 0}
    proposal["proposed_by"] = ids["user"]
    p, n = t.builder_proposals, t.notifications
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0143 knows no plugin proposal
        conn.execute(insert(p).values({**proposal, "kind": "plugin"}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0160")
    assert {"opened_run_id", "outcome"} <= columns(hub_db, "builder_proposals")
    decided = {"decided_by": ids["user"], "decided_at": func.now(), "state": "applied", "applied_version": 1}
    notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "builder_proposal", "title": "Plugin"}
    with live.connect(hub_db) as conn:
        for bad in (
            {"kind": "secrets"},
            {"kind": "plugin", **decided, "outcome": ""},
            {"kind": "plugin", "outcome": "x" * 2001},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(p).values({**proposal, **bad}))
        conn.execute(insert(p).values({**proposal, "kind": "plugin", **decided, "outcome": "@builder took the task"}))
        conn.execute(insert(p).values({**proposal, "kind": "plugin_install"}))
        conn.execute(insert(p).values({**proposal, "kind": "plugin_listing"}))
        conn.execute(insert(p).values({**proposal, "kind": "policy"}))
        for number, kind in enumerate(("plugin", "plugin_install", "plugin_listing", "policy"), 1):
            conn.execute(insert(n).values({**notice, "details": {"proposal": number, "kind": kind}}))
    assert query(hub_db, select(p.c.kind).order_by(p.c.id)) == [
        ("plugin",),
        ("plugin_install",),
        ("plugin_listing",),
        ("policy",),
    ]
    # Going back drops the proposals of the three kinds with their notices, and the two columns.
    move_to(hub_db, "0159", down=True)
    assert not {"opened_run_id", "outcome"} & columns(hub_db, "builder_proposals")
    assert query(hub_db, select(n.c.details["kind"].as_string())) == [("policy",)]
    assert query(hub_db, select(p.c.kind)) == [("policy",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n))
        conn.execute(delete(p))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0160") :]


def test_0222_takes_proposals_of_an_agent_system_and_going_back_drops_them(hub_db):
    below = "0221"  # 0222's down_revision
    move_to(hub_db, below)
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    proposal = {"project_id": ids["project"], "change": {"set": {}, "unset": []}, "summary": "s", "base_version": 0}
    proposal["proposed_by"] = ids["user"]
    p, n = t.builder_proposals, t.notifications
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0160 knows no system proposal
        conn.execute(insert(p).values({**proposal, "kind": "system", "target": {"system": "support"}}))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0222")
    notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "builder_proposal", "title": "System"}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(p).values({**proposal, "kind": "systems"}))
        conn.execute(insert(p).values({**proposal, "kind": "system", "target": {"system": "support"}}))
        conn.execute(insert(p).values({**proposal, "kind": "goal"}))
        for number, kind in enumerate(("system", "goal"), 1):
            conn.execute(insert(n).values({**notice, "details": {"proposal": number, "kind": kind}}))
    # Going back drops the proposals of an agent system with their notices.
    move_to(hub_db, below, down=True)
    assert query(hub_db, select(n.c.details["kind"].as_string())) == [("goal",)]
    assert query(hub_db, select(p.c.kind)) == [("goal",)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(n))
        conn.execute(delete(p))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0222") :]


def test_0161_closes_a_curator_change_with_no_plan_and_going_back_opens_it_again(hub_db):
    move_to(hub_db, "0160")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    before = query(hub_db, SNAPSHOT)
    t = hub_tables
    label = {"level": "internal"}
    with live.connect(hub_db) as conn:
        run_id = one(conn, _author_run(ids))
        proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "corrections", "kind": "memory"}
        proposal |= {"title": "Remember the port", "paths": [], "tier": 1, "tier_reasons": ["memory"]}
        proposal |= {"evidence": [], "evidence_count": 1, "draft": {}, "fingerprint": "f" * 64, "label": label}
        proposal_id = one(conn, insert(t.proposals).values(proposal).returning(t.proposals.c.id))
        change = {"project_id": ids["project"], "proposal_id": proposal_id, "tier": 1, "state": "open"}
        change_id = one(conn, insert(t.curator_changes).values(change).returning(t.curator_changes.c.id))
    closed = (
        update(t.curator_changes).values(state="closed", reason="covered").where(t.curator_changes.c.id == change_id)
    )
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0017: only an open change has no plan
        conn.execute(closed)
    move_to(hub_db, "0161")
    with live.connect(hub_db) as conn:
        conn.execute(closed)
        for state in ("planned", "merged"):
            with pytest.raises(errors.CheckViolation):  # a change of any other state still has its plan
                conn.execute(update(t.curator_changes).values(state=state).where(t.curator_changes.c.id == change_id))
    # Going back opens the change closed with no plan again, its reason kept, and puts the check of 0017 back.
    move_to(hub_db, "0160", down=True)
    c = t.curator_changes
    assert query(hub_db, select(c.c.state, c.c.reason)) == [("open", "covered")]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(closed)
    with live.connect(hub_db) as conn:
        conn.execute(delete(c))
        conn.execute(delete(t.proposals))
        conn.execute(delete(t.runs).where(t.runs.c.id == run_id))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0161") :]


def test_0162_takes_probes_of_a_plugins_rule_with_no_change_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0161")
    t = hub_tables
    label = {"level": "internal"}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="northwind", publisher="acme").returning(t.plugins.c.id))
    probe = {"project_id": ids["project"], "repo": "demo", "task": "Write the post", "label": label}
    probe |= {"verify": "test -s posts/new.md", "source": "plugin"}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0130 knows no plugin source
        conn.execute(insert(t.curator_probes).values(probe))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0162")
    assert {"plugin_id", "ref", "arms"} <= columns(hub_db, "curator_probes")
    arms = {"on": {"AGENTS.md": "Cite a source."}, "off": {"AGENTS.md": ""}}
    plugin_probe = {**probe, "plugin_id": plugin_id, "ref": "cite-sources", "arms": arms}
    with live.connect(hub_db) as conn:
        probe_id = one(conn, insert(t.curator_probes).values(plugin_probe).returning(t.curator_probes.c.id))
        for bad in (
            probe,  # a plugin probe names its plugin, its ref and its arms
            {**plugin_probe, "ref": ""},
            {**plugin_probe, "ref": "r" * 201},
            {**plugin_probe, "arms": []},
            {**plugin_probe, "source": "admin"},  # another source names a proposal or a change, and no plugin
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t.curator_probes).values(bad))
        with pytest.raises(errors.UniqueViolation):  # one active probe per project, plugin and ref
            conn.execute(insert(t.curator_probes).values(plugin_probe))
        conn.execute(update(t.curator_probes).values(state="retired").where(t.curator_probes.c.id == probe_id))
        conn.execute(insert(t.curator_probes).values(plugin_probe))
        week = {"project_id": ids["project"], "probe_id": probe_id, "week": date(2026, 10, 26), "runtime": "codex"}
        conn.execute(insert(t.curator_probe_runs).values({**week, "k": 3}))  # the week of a plugin probe: no change
        plan_check = select(func.pg_get_constraintdef(PG_CONSTRAINT.c.oid, type_=Text)).where(
            PG_CONSTRAINT.c.conname == "runs_kind_plan_check"
        )
        assert "'probe'" in one(conn, plan_check)  # a probe run may name no plan
    # Going back deletes the plugin probes and their weeks and drops the three columns.
    move_to(hub_db, "0161", down=True)
    assert not {"plugin_id", "ref", "arms"} & columns(hub_db, "curator_probes")
    assert query(hub_db, select(func.count()).select_from(t.curator_probe_runs)) == [(0,)]
    assert query(hub_db, select(func.count()).select_from(t.curator_probes)) == [(0,)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.plugins).where(t.plugins.c.id == plugin_id))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0162") :]


def test_0163_makes_the_tables_of_the_feature_docs_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0162")
    assert not pg.DOCS_TABLES & tables(hub_db)
    move_to(hub_db, "0163")
    assert pg.DOCS_TABLES <= tables(hub_db)
    t, image = hub_tables.docs, "a" * 64
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        user, project = ids["user"], ids["project"]
        document = {"project_id": project, "slug": "guide", "title": "Guide", "label": {"level": "internal"}}
        document_id = one(
            conn, insert(t.documents).values(**document, latest_version=1, created_by=user).returning(t.documents.c.id)
        )
        version = {"document_id": document_id, "number": 1, "title": "Guide", "body": "# Guide", "author_id": user}
        version_id = one(conn, insert(t.versions).values(version).returning(t.versions.c.id))
        held = {"project_id": project, "sha256": image, "media_type": "image/png", "size": 10, "uploaded_by": user}
        conn.execute(insert(t.images).values(held))
        shown = {"version_id": version_id, "name": "shots/board.png", "project_id": project, "sha256": image}
        conn.execute(insert(t.version_images).values(shown))
        for table, bad in (
            (t.documents, {**document, "slug": "Guide", "latest_version": 1, "created_by": user}),
            (t.documents, {**document, "slug": "other", "latest_version": 0, "created_by": user}),
            (t.versions, {**version, "number": 2, "body": "x" * 500_001}),
            (t.images, {**held, "sha256": "b" * 64, "media_type": "image/svg+xml"}),
            (t.images, {**held, "sha256": "not a hash"}),
            (t.version_images, {**shown, "name": "../secret.png"}),
            (t.version_images, {**shown, "name": "shots/.hidden.png"}),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(table).values(bad))
        with pytest.raises(errors.ForeignKeyViolation):  # an image a version shows is an image of the project
            conn.execute(insert(t.version_images).values({**shown, "name": "other.png", "sha256": "c" * 64}))
    # Going back drops the four tables.
    move_to(hub_db, "0162", down=True)
    assert not pg.DOCS_TABLES & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0163") :]


def test_0164_chat_label_adds_the_chats_level_and_sinks_of_kind_channel_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0163")
    t = hub_tables
    assert "label_override" not in columns(hub_db, "chats")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        chat_id = one(conn, insert(t.chats).values(title="Bridged", created_by=ids["user"]).returning(t.chats.c.id))
    telegram = {
        "project_id": ids["project"],
        "sink_id": "telegram",
        "kind": "channel",
        "clearance": {"level": "public"},
    }
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0001 knows no sink of kind channel
        conn.execute(insert(t.project_sinks).values(telegram))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0164")
    assert "label_override" in columns(hub_db, "chats")
    chats = t.chats
    override = {"level": "public", "projects": ["demo"]}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.project_sinks).values(telegram))
        conn.execute(update(chats).values(label_override=override).where(chats.c.id == chat_id))
        assert one(conn, select(chats.c.label_override).where(chats.c.id == chat_id)) == override
        with pytest.raises(errors.CheckViolation):  # the level and the projects it lowers: an object
            conn.execute(update(chats).values(label_override=["public"]).where(chats.c.id == chat_id))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # a kind the schema does not know
        conn.execute(insert(t.project_sinks).values({**telegram, "sink_id": "fax", "kind": "fax"}))
    # Going back deletes the sinks of kind channel and drops the column: every chat's label is the default again.
    move_to(hub_db, "0163", down=True)
    assert "label_override" not in columns(hub_db, "chats")
    sinks = select(t.project_sinks.c.sink_id).where(t.project_sinks.c.kind == "channel")
    assert query(hub_db, sinks) == []
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(t.project_sinks).values(telegram))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0164") :]


def test_0165_chat_bridges_adds_bridges_their_codes_and_messages_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0164")
    t = hub_tables
    assert not pg.CHAT_BRIDGE_TABLES & tables(hub_db)
    assert "via" not in columns(hub_db, "chat_messages")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        chat_id = one(conn, insert(t.chats).values(title="Bridged", created_by=ids["user"]).returning(t.chats.c.id))
        said = {"chat_id": chat_id, "seq": 1, "author_user_id": ids["user"], "body": "hi", "label": []}
        message_id = one(conn, insert(t.chat_messages).values(said).returning(t.chat_messages.c.id))
        plugin_id = one(conn, insert(t.plugins).values(name="northwind", publisher="acme").returning(t.plugins.c.id))
        delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "kind": "chat.bridge", "contribution": "b"}
        delivery["payload"] = {"bridge_id": 1, "what": "message", "message_id": message_id}
        with pytest.raises(errors.CheckViolation):  # 0164 knows no event chat.bridge
            conn.execute(insert(t.plugin_deliveries).values(delivery))
    before = query(hub_db, SNAPSHOT)
    move_to(hub_db, "0165")
    assert pg.CHAT_BRIDGE_TABLES <= tables(hub_db)
    assert "via" in columns(hub_db, "chat_messages")
    b, codes, carried = t.chat_bridges, t.chat_bridge_codes, t.chat_bridge_messages
    bridge = {"chat_id": chat_id, "plugin": "northwind-chat", "kind": "northwind", "external_id": "g-100"}
    with live.connect(hub_db) as conn:
        bridge_id = one(conn, insert(b).values({**bridge, "linked_by": ids["user"]}).returning(b.c.id))
        assert one(conn, select(b.c.config).where(b.c.id == bridge_id)) == {}
        conn.execute(insert(t.plugin_deliveries).values(delivery))
        conn.execute(update(t.chat_messages).values(via="northwind").where(t.chat_messages.c.id == message_id))
        out = {"bridge_id": bridge_id, "message_id": message_id, "direction": "out", "external_id": "m-1"}
        conn.execute(insert(carried).values(out))
        code = {"chat_id": chat_id, "user_id": ids["user"], "token_id": ids["token"], "kind": "northwind"}
        code |= {"code_hash": "c" * 64, "expires_at": func.now() + timedelta(minutes=10)}
        conn.execute(insert(codes).values(code))
        for table, bad in (
            (b, {**bridge, "external_id": "g-101", "kind": "North wind"}),  # a kind of channel as a manifest names one
            (b, {**bridge, "external_id": ""}),
            (b, {**bridge, "external_id": "x" * 201}),
            (b, {**bridge, "external_id": "g-102", "config": ["a"]}),  # an object
            (b, {**bridge, "external_id": "g-103", "unlinked_via": "fax", "unlinked_at": func.now()}),
            (b, {**bridge, "external_id": "g-104", "unlinked_at": func.now()}),  # unlinked from somewhere
            (carried, {**out, "direction": "sideways", "external_id": "m-2"}),
            (codes, {**code, "code_hash": "d" * 64, "kind": "North wind"}),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(table).values(bad))
        with pytest.raises(errors.CheckViolation):
            conn.execute(update(t.chat_messages).values(via="Not a kind").where(t.chat_messages.c.id == message_id))
        with pytest.raises(errors.UniqueViolation):  # a group bridges one chat while it is linked
            conn.execute(insert(b).values(bridge))
        with pytest.raises(errors.UniqueViolation):  # a group's message maps once per bridge
            conn.execute(insert(carried).values({**out, "direction": "in"}))
        gone = {"unlinked_at": func.now(), "unlinked_via": "bot"}
        conn.execute(update(b).values(gone).where(b.c.id == bridge_id))
        conn.execute(insert(b).values(bridge))  # unlinked, the group links again
    # Going back deletes the deliveries of chat.bridge and drops the tables and the column; the message stays.
    move_to(hub_db, "0164", down=True)
    assert not pg.CHAT_BRIDGE_TABLES & tables(hub_db)
    assert "via" not in columns(hub_db, "chat_messages")
    assert query(hub_db, select(func.count()).select_from(t.plugin_deliveries)) == [(0,)]
    assert query(hub_db, select(t.chat_messages.c.body)) == [("hi",)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(t.plugin_deliveries).values(delivery))
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0165") :]


def test_0166_run_access_takes_tokens_of_runs_and_their_leases_and_going_back_refuses_while_one_is_recorded(hub_db):
    move_to(hub_db, "0165")
    t = hub_tables
    assert "as_owner" not in columns(hub_db, "runs") and "token_id" not in columns(hub_db, "credential_leases")
    hashed = {"token_hash": "b" * 64, "host": "run:1", "expires_at": func.now() + timedelta(days=90)}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run = {
            "project_id": ids["project"],
            "kind": "judge",  # a run on no plan: the schema alone is under test
            "dispatched_by": ids["user"],
            "dispatched_via": "machine",
            "requested_runtime": "claude-code",
            "runtime": "claude-code",
            "mode": "headless",
            "approval": "auto",
            "timeout_s": 600,
            "repos": [{"repo": "lumen", "branch": "plan/report"}],
        }
        run_id = one(conn, insert(t.runs).values(run).returning(t.runs.c.id))
        worker_id = one(conn, _worker_row(ids, ids["token"], "mac-mini", 1))
        with pytest.raises(errors.CheckViolation):  # 0165 knows no token of kind run
            conn.execute(insert(t.tokens).values(user_id=ids["user"], kind="run", **hashed))
    move_to(hub_db, "0166")
    assert "as_owner" in columns(hub_db, "runs") and "token_id" in columns(hub_db, "credential_leases")
    assert query(hub_db, select(t.runs.c.as_owner).where(t.runs.c.id == run_id)) == [(False,)]
    cl = t.credential_leases
    sealed = {"sealed_value": b"x" * 32, "nonce": b"n" * 12, "key_id": "0123abcd"}
    lease = {"run_id": run_id, "worker_id": worker_id, "provider": "run-access", "target": "EVO_HUB_TOKEN"}
    with live.connect(hub_db) as conn:
        conn.execute(update(t.runs).values(as_owner=True).where(t.runs.c.id == run_id))
        token_id = one(
            conn, insert(t.tokens).values(user_id=ids["user"], kind="run", **hashed).returning(t.tokens.c.id)
        )
        conn.execute(insert(cl).values(**lease, **sealed, token_id=token_id))
    for bad, error in (
        ({**lease, "token_id": None}, errors.CheckViolation),  # a run-access lease names its token
        ({**lease, "provider": "github-app", "token_id": token_id}, errors.CheckViolation),  # and no other lease does
        ({**lease, "provider": "sideways", "token_id": None}, errors.CheckViolation),
        ({**lease, "token_id": token_id}, errors.UniqueViolation),  # one lease per token
    ):
        with live.connect(hub_db) as conn, pytest.raises(error):
            conn.execute(insert(cl).values(bad))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # a token keeps a host, as before
        conn.execute(
            insert(t.tokens).values(user_id=ids["user"], kind="run", **{**hashed, "token_hash": "c" * 64, "host": None})
        )
    with pytest.raises(Exception, match="a token of kind run or a lease of provider run-access is recorded"):
        move_to(hub_db, "0165", down=True)
    with live.connect(hub_db) as conn:
        conn.execute(delete(cl).where(cl.c.run_id == run_id))
    with pytest.raises(Exception, match="a token of kind run or a lease of provider run-access is recorded"):
        move_to(hub_db, "0165", down=True)  # the token alone still holds it back
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.tokens).where(t.tokens.c.id == token_id))
    move_to(hub_db, "0165", down=True)
    assert "as_owner" not in columns(hub_db, "runs") and "token_id" not in columns(hub_db, "credential_leases")
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(t.tokens).values(user_id=ids["user"], kind="run", **hashed))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0166") :]


def test_0167_keeps_what_a_credential_request_asks_for_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0166")
    t = hub_tables
    assert "credential_request" not in columns(hub_db, "decisions")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        before = one(conn, _decision_row(ids, run_id, "wait-helper"))
    move_to(hub_db, "0167")
    d = t.decisions
    assert query(hub_db, select(d.c.credential_request).where(d.c.id == before)) == [(None,)]
    request = {"env_var": "NORTHWIND_DEPLOY_KEY", "secret_name": "northwind-deploy-key", "hub_account": True}
    with live.connect(hub_db) as conn:
        kept = one(
            conn, _decision_row(ids, run_id, "wait-helper").values(category="credential", credential_request=request)
        )
        one(conn, _decision_row(ids, run_id, "wait-helper").values(category="credential"))  # asked as before: none
        for bad in (
            {"credential_request": request},  # on a decision of another category
            {"category": "credential", "credential_request": [request]},
            {"category": "credential", "credential_request": "NORTHWIND_DEPLOY_KEY"},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(_decision_row(ids, run_id, "wait-helper").values(**bad))
    assert query(hub_db, select(d.c.credential_request).where(d.c.id == kept)) == [(request,)]
    move_to(hub_db, "0166", down=True)
    assert "credential_request" not in columns(hub_db, "decisions")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0167") :]


def test_0168_says_since_when_a_run_runs_as_its_owner_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0167")
    r = hub_tables.runs
    assert "as_owner_since" not in columns(hub_db, "runs")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        let = one(conn, _author_run(ids, as_owner=True))
        plain = one(conn, _author_run(ids))
    move_to(hub_db, "0168")
    since = select(r.c.id, r.c.as_owner_since == r.c.queued_at, r.c.as_owner_since.is_(None)).order_by(r.c.id)
    assert query(hub_db, since) == [(let, True, False), (plain, None, True)], "a run let before gets its queue time"
    with live.connect(hub_db) as conn:
        conn.execute(update(r).values(as_owner=False, as_owner_since=None).where(r.c.id == let))  # stopped
        with pytest.raises(errors.CheckViolation):  # a run that does not run as its owner has no such time
            conn.execute(update(r).values(as_owner_since=func.now()).where(r.c.id == plain))
    move_to(hub_db, "0167", down=True)
    assert "as_owner_since" not in columns(hub_db, "runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0168") :]


def test_0169_keeps_a_plugins_records_with_their_levels_and_leases_and_going_back_drops_them_and_the_grant(hub_db):
    move_to(hub_db, "0168")
    t = hub_tables
    assert "records_level" not in columns(hub_db, "project_plugins")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="vault", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        granted = {"project_id": ids["project"], "plugin_id": plugin_id, "enabled_by": ids["user"]}
        granted |= {"granted_by": ids["user"], "permissions": ["runs:read"]}
        conn.execute(insert(t.project_plugins).values(granted))
        with pytest.raises(errors.CheckViolation):  # 0168 knows no records:use
            conn.execute(update(t.project_plugins).values(permissions=["records:use"]))
    move_to(hub_db, "0169")
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [("0169",)]
    assert {"plugin_records", "plugin_record_leases"} <= {
        row[0] for row in query(hub_db, select(INFO_TABLES.c.table_name))
    }
    row = {"project_id": ids["project"], "plugin_id": plugin_id, "collection": "notes", "key": "a", "level": "internal"}
    row |= {"body": {"text": "x"}, "created_by": ids["user"], "updated_by": ids["user"]}
    with live.connect(hub_db) as conn:
        conn.execute(update(t.project_plugins).values(permissions=["runs:read", "records:use"], records_level="public"))
        conn.execute(insert(t.plugin_records).values(row))
        conn.execute(insert(t.plugin_records).values({**row, "key": "job", "created_by": None, "updated_by": None}))
        conn.execute(
            insert(t.plugin_record_leases).values(
                token_hash="c" * 64,
                plugin_id=plugin_id,
                project_id=ids["project"],
                user_id=ids["user"],
                max_level="internal",
                expires_at=func.now() + timedelta(minutes=1),
            )
        )
    assert query(hub_db, select(t.plugin_records.c.key, t.plugin_records.c.revision).order_by("key")) == [
        ("a", 1),
        ("job", 1),
    ]
    for bad in (
        {"key": ""},
        {"key": "k" * 201},
        {"collection": "Bad Name"},
        {"revision": 0},
        {"body": [1]},
        {"level": None},
    ):
        with live.connect(hub_db) as conn, pytest.raises((errors.CheckViolation, errors.NotNullViolation)):
            conn.execute(insert(t.plugin_records).values({**row, "key": "z", **bad}))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):  # records are kept, not cascaded
        conn.execute(t.plugins.delete().where(t.plugins.c.id == plugin_id))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(
            insert(t.plugin_record_leases).values(
                token_hash="c" * 64,
                plugin_id=plugin_id,
                project_id=ids["project"],
                user_id=ids["user"],
                expires_at=func.now(),
            )
        )
    move_to(hub_db, "0168", down=True)
    assert "records_level" not in columns(hub_db, "project_plugins")
    assert not pg.PLUGIN_RECORD_TABLES & tables(hub_db)
    assert query(hub_db, select(t.project_plugins.c.permissions)) == [(["runs:read"],)], "records:use goes from grants"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0169") :]


def test_0170_marks_a_project_self_managed_with_its_trusted_owners_and_scopes_a_plugin_to_one_project(hub_db):
    move_to(hub_db, "0169")
    t = hub_tables
    assert "self_managed" not in columns(hub_db, "projects")
    assert "project_id" not in columns(hub_db, "plugins")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="vault", publisher="acme").returning(t.plugins.c.id))
    move_to(hub_db, "0170")
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [("0170",)]
    p = t.projects
    assert query(hub_db, select(p.c.self_managed, p.c.trusted_owners)) == [(False, [])], "no project is self-managed"
    assert query(hub_db, select(t.plugins.c.project_id)) == [(None,)], "a plugin of the hub belongs to no project"
    with live.connect(hub_db) as conn:
        conn.execute(update(p).values(self_managed=True, trusted_owners=["bachtha"]))
        conn.execute(update(t.plugins).values(project_id=ids["project"]).where(t.plugins.c.id == plugin_id))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(update(t.plugins).values(project_id=ids["project"] + 1000))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(p.delete().where(p.c.id == ids["project"]))
    move_to(hub_db, "0169", down=True)
    assert "self_managed" not in columns(hub_db, "projects")
    assert "project_id" not in columns(hub_db, "plugins")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0170") :]


def test_0171_takes_deliveries_of_an_approved_use_case_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0170")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="loop", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
    delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "contribution": "loop", "payload": {"v": 1}}
    kind = "srs.use_case.approved"
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0170 takes no such kind
        conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": kind}))
    move_to(hub_db, "0171")
    with live.connect(hub_db) as conn:
        for name in ("run.state", "srs.version.approved", kind):
            conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": name}))
        conn.execute(insert(t.hub_events).values(project_id=ids["project"], kind=kind, payload={"v": 1}))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(t.plugin_deliveries).values({**delivery, "kind": "srs.use_case.dropped"}))
    # Going back deletes the deliveries and the hub's events of the kind.
    move_to(hub_db, "0170", down=True)
    assert query(hub_db, select(t.plugin_deliveries.c.kind).order_by(t.plugin_deliveries.c.id)) == [
        ("run.state",),
        ("srs.version.approved",),
    ]
    assert query(hub_db, select(t.hub_events.c.kind)) == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0171") :]


def test_0172_adds_the_srs_scope_of_a_goal_and_the_ledger_of_delivery_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0171")
    assert not {"srs_document_id", "srs_heading"} & columns(hub_db, "goal_revisions")
    assert "srs_delivery" not in tables(hub_db)
    move_to(hub_db, "0172")
    assert {"srs_document_id", "srs_heading"} <= columns(hub_db, "goal_revisions")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        document = insert(t.srs.documents).values(
            project_id=ids["project"], slug="demo-shop", title="Demo Shop", label={}, created_by=ids["user"]
        )
        document_id = one(conn, document.returning(t.srs.documents.c.id))
        row = {"project_id": ids["project"], "document_id": document_id, "code_key": "uc ord-1", "code": "UC ORD-1"}
        conn.execute(insert(t.srs_delivery).values({**row, "state": "delivered", "source": "kg"}))
        for bad in ({"state": "done", "source": "kg"}, {"state": "unknown", "source": "web"}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t.srs_delivery).values({**row, "code_key": "uc ord-2", **bad}))
            conn.rollback()
    assert query(hub_db, select(t.srs_delivery.c.state, t.srs_delivery.c.evidence)) == [("delivered", {})]
    move_to(hub_db, "0171", down=True)
    assert not {"srs_document_id", "srs_heading"} & columns(hub_db, "goal_revisions")
    assert "srs_delivery" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0172") :]


def test_0173_adds_the_confirmed_baselines_of_goals_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0172")
    assert "srs_baselines" not in tables(hub_db)
    move_to(hub_db, "0173")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        document = insert(t.srs.documents).values(
            project_id=ids["project"], slug="demo-shop", title="Demo Shop", label={}, created_by=ids["user"]
        )
        document_id = one(conn, document.returning(t.srs.documents.c.id))
        goal_id = one(
            conn,
            insert(t.goals).values(project_id=ids["project"], number=1, revision=1).returning(t.goals.c.id),
        )
        row = {"goal_id": goal_id, "project_id": ids["project"], "document_id": document_id}
        conn.execute(insert(t.srs_baselines).values(row))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(t.srs_baselines).values(row))
    assert query(hub_db, select(t.srs_baselines.c.counts)) == [({},)]
    move_to(hub_db, "0172", down=True)
    assert "srs_baselines" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0173") :]


def test_0174_lets_a_core_plugin_be_the_actor_of_a_decision_or_a_dismissal_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0173")
    d, e, dismissals = hub_tables.kg_decisions, hub_tables.kg_decision_events, hub_tables.kg_review_dismissals
    assert "actor_plugin" not in columns(hub_db, "kg_decision_events")
    assert "dismissed_by_plugin" not in columns(hub_db, "kg_review_dismissals")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        project = ids["project"]
        node = {"project_id": project, "kind": "deprecate", "state": "active", "src": "app:file:a.py"}
        first = conn.execute(insert(d).values({**node, "number": 1}).returning(d.c.id)).scalar_one()
        conn.execute(insert(d).values({**node, "number": 2, "src": "app:file:b.py"}))
        event = {"project_id": project, "rev": 1, "decision_id": first, "action": "decide", "actor_id": ids["user"]}
        conn.execute(insert(e).values({**event, "reason": "a member's"}))
        row = {
            "project_id": project,
            "fingerprint": "r:0123456789abcdef",
            "rule": "possible_duplicate",
            "reason": "a member's",
            "dismissed_by": ids["user"],
        }
        conn.execute(insert(dismissals).values(row))
    move_to(hub_db, "0174")
    assert "actor_plugin" in columns(hub_db, "kg_decision_events")
    assert "dismissed_by_plugin" in columns(hub_db, "kg_review_dismissals")
    with live.connect(hub_db) as conn:
        member_less = {k: v for k, v in event.items() if k != "actor_id"}
        conn.execute(
            insert(e).values({**member_less, "rev": 2, "actor_plugin": "jev@typesafe", "reason": "a plugin's"})
        )
        conn.execute(
            insert(dismissals).values(
                {
                    **row,
                    "fingerprint": "r:fedcba9876543210",
                    "dismissed_by": None,
                    "dismissed_by_plugin": "jev@typesafe",
                }
            )
        )
        for table, bad_rows in (
            (
                e,
                (
                    {**event, "rev": 3, "actor_plugin": "jev@typesafe", "reason": "x"},  # a member and a plugin
                    {**member_less, "rev": 3, "reason": "x"},  # neither
                    {**member_less, "rev": 3, "actor_plugin": "", "reason": "x"},
                    {**member_less, "rev": 3, "actor_plugin": "p" * 64, "reason": "x"},
                ),
            ),
            (
                dismissals,
                (
                    {**row, "fingerprint": "r:1", "dismissed_by_plugin": "jev@typesafe"},
                    {**row, "fingerprint": "r:2", "dismissed_by": None},
                    {**row, "fingerprint": "r:3", "dismissed_by": None, "dismissed_by_plugin": ""},
                ),
            ),
        ):
            for bad in bad_rows:
                with pytest.raises(errors.CheckViolation):
                    conn.execute(insert(table).values(bad))
    move_to(hub_db, "0173", down=True)
    assert "actor_plugin" not in columns(hub_db, "kg_decision_events")
    assert "dismissed_by_plugin" not in columns(hub_db, "kg_review_dismissals")
    assert query(hub_db, select(func.count()).select_from(dismissals)) == [(1,)], "the plugin's dismissal goes"
    assert query(hub_db, select(func.count()).select_from(e)) == [(2,)], "its step of the history stays"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0174") :]


def test_0175_adds_the_ledger_of_loaded_answers_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0174")
    assert "context_answer_loads" not in tables(hub_db)
    move_to(hub_db, "0175")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run = {
            "project_id": ids["project"],
            "kind": "judge",  # a run on no plan: the schema alone is under test
            "dispatched_by": ids["user"],
            "dispatched_via": "machine",
            "requested_runtime": "claude-code",
            "runtime": "claude-code",
            "mode": "headless",
            "approval": "auto",
            "timeout_s": 600,
            "repos": [{"repo": "lumen", "branch": "plan/report"}],
        }
        run_id = one(conn, insert(t.runs).values(run).returning(t.runs.c.id))
        row = {
            "run_id": run_id,
            "project_id": ids["project"],
            "source": "decision",
            "source_id": 7,
            "scope_key": "repo:lumen",
        }
        conn.execute(insert(t.context_answer_loads).values(row))
        conn.execute(insert(t.context_answer_loads).values({**row, "source": "memory"}))
        with pytest.raises(errors.UniqueViolation):  # a run loads an answer once
            conn.execute(insert(t.context_answer_loads).values(row))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(t.context_answer_loads).values({**row, "source": "chat"}))
    assert query(hub_db, select(func.count()).select_from(t.context_answer_loads)) == [(2,)]
    move_to(hub_db, "0174", down=True)
    assert "context_answer_loads" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0175") :]


SCHEDULES_0067 = table(  # release_schedules as 0067 made it, cycle_budget_usd until 0176
    "release_schedules",
    *(column(name) for name in ("id", "project_id", "repo", "check_at", "timezone", "target_ref", "tag_pattern")),
    column("paths", JSONB),
    *(column(name) for name in ("workflow", "cycle_budget_usd", "owner_id", "updated_by")),
)
CYCLES_0067 = table(  # release_cycles as 0067 made it, budget_usd until 0176
    "release_cycles",
    *(column(name) for name in ("id", "project_id", "schedule_id", "start", "owner_id", "local_day", "target_ref")),
    *(column(name) for name in ("budget_usd", "stop_cause")),
)


def test_0176_drops_the_cost_cap_of_a_release_cycle_and_going_back_puts_the_default_cap_back(hub_db):
    move_to(hub_db, "0175")
    s, c = SCHEDULES_0067, CYCLES_0067
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        schedule = {"project_id": ids["project"], "repo": "evo-agents", "check_at": "06:00", "timezone": "UTC"}
        schedule |= {"target_ref": "nightly", "tag_pattern": "v*", "workflow": "release.yml", "paths": ["uv.lock"]}
        schedule |= {"cycle_budget_usd": 150.0, "owner_id": ids["user"], "updated_by": ids["user"]}
        schedule_id = one(conn, insert(s).values(schedule).returning(s.c.id))
        cycle = {"project_id": ids["project"], "schedule_id": schedule_id, "start": "fix", "owner_id": ids["user"]}
        cycle |= {"local_day": date(2026, 10, 28), "target_ref": "nightly", "budget_usd": 400.0, "stop_cause": "budget"}
        conn.execute(insert(c).values(cycle))
    move_to(hub_db, "0176")
    assert "cycle_budget_usd" not in columns(hub_db, "release_schedules")
    assert "budget_usd" not in columns(hub_db, "release_cycles")
    t = hub_tables
    assert query(hub_db, select(t.release_cycles.c.stop_cause)) == [("budget",)], "a stop of the cap stays readable"
    for statement in (  # the rest of each check holds
        update(t.release_schedules).values(check_at="25:00"),
        update(t.release_schedules).values(paths=[]),
        update(t.release_cycles).values(stop_cause="cap"),
        update(t.release_cycles).values(state="lost"),
    ):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(statement)
    move_to(hub_db, "0175", down=True)
    assert query(hub_db, select(s.c.cycle_budget_usd)) == [(200.0,)]
    assert query(hub_db, select(c.c.budget_usd)) == [(200.0,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0067's cap check is back
        conn.execute(update(s).values(cycle_budget_usd=0.5))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0176") :]


def test_0177_lets_the_hub_answer_a_credential_request_and_going_back_names_its_owner_as_the_answerer(hub_db):
    move_to(hub_db, "0176")
    d = hub_tables.decisions
    request = {"env_var": "NORTHWIND_DEPLOY_KEY", "secret_name": "northwind-deploy-key", "hub_account": False}
    answered = {"state": "answered", "answer_option": "a", "answer_text": "Leased.", "answered_at": func.now()}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        asked = _decision_row(ids, run_id, "wait-helper").values(category="credential", credential_request=request)
        decision_id = one(conn, asked)
        with pytest.raises(errors.CheckViolation):  # only a wait was answered by nobody before 0177
            conn.execute(update(d).values(answered).where(d.c.id == decision_id))
    move_to(hub_db, "0177")
    with live.connect(hub_db) as conn:
        conn.execute(update(d).values(answered).where(d.c.id == decision_id))
        plain = one(conn, _decision_row(ids, run_id, "wait-helper").values(category="credential"))
        scope = one(conn, _decision_row(ids, run_id, "wait-helper"))
        for other in (plain, scope):  # a decision that is no credential request still needs who answered it
            with pytest.raises(errors.CheckViolation):
                conn.execute(update(d).values(answered).where(d.c.id == other))
    move_to(hub_db, "0176", down=True)
    assert query(hub_db, select(d.c.answered_by).where(d.c.id == decision_id)) == [(ids["user"],)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0140's check is back
        conn.execute(update(d).values(answered_by=None).where(d.c.id == decision_id))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0177") :]


def test_0180_says_which_loop_and_run_took_a_decision_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0179")
    d, e = hub_tables.kg_decisions, hub_tables.kg_decision_events
    assert "origin" not in columns(hub_db, "kg_decision_events")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        node = {"project_id": ids["project"], "kind": "deprecate", "state": "active", "src": "app:file:a.py"}
        first = conn.execute(insert(d).values({**node, "number": 1}).returning(d.c.id)).scalar_one()
        event = {"project_id": ids["project"], "decision_id": first, "action": "decide", "actor_id": ids["user"]}
        conn.execute(insert(e).values({**event, "rev": 1, "reason": "by hand"}))
        run_id = one(conn, _author_run(ids))
    move_to(hub_db, "0180")
    assert {"origin", "run_id"} <= set(columns(hub_db, "kg_decision_events"))
    with live.connect(hub_db) as conn:
        conn.execute(
            insert(e).values({**event, "rev": 2, "reason": "a fix", "origin": "kg-optimize", "run_id": run_id})
        )
        conn.execute(insert(e).values({**event, "rev": 3, "reason": "a fix", "origin": "kg-optimize"}))
        for bad in (
            {**event, "rev": 4, "reason": "x", "run_id": run_id},  # a run and no origin
            {**event, "rev": 4, "reason": "x", "origin": ""},
            {**event, "rev": 4, "reason": "x", "origin": "o" * 64},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(e).values(bad))
        conn.execute(delete(hub_tables.runs).where(hub_tables.runs.c.id == run_id))
    kept = select(e.c.rev, e.c.origin, e.c.run_id).order_by(e.c.rev)
    assert query(hub_db, kept) == [(1, None, None), (2, "kg-optimize", None), (3, "kg-optimize", None)]
    move_to(hub_db, "0179", down=True)
    assert "origin" not in columns(hub_db, "kg_decision_events")
    assert query(hub_db, select(func.count()).select_from(e)) == [(3,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0180") :]


def test_0181_keeps_whether_a_project_is_searched_by_meaning_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0180")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0181")
    t = hub_tables.kg_semantic
    row = {"project_id": ids["project"], "model": "BAAI/bge-m3"}
    with live.connect(hub_db) as conn:
        for bad in ({**row, "mode": "maybe"}, {**row, "mode": "on", "model": ""}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t).values(bad))
        conn.execute(insert(t).values({**row, "mode": "index", "updated_by": ids["user"]}))
    assert query(hub_db, select(t.c.mode, t.c.model)) == [("index", "BAAI/bge-m3")]
    move_to(hub_db, "0180", down=True)
    assert "kg_semantic" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0181") :]


def test_0182_keeps_one_kg_optimize_run_in_flight_a_project_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0181")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0182")
    t = hub_tables.kg_optimize_runs
    row = {"project_id": ids["project"], "via": "manual", "state": "measuring", "body": {}}
    with live.connect(hub_db) as conn:
        for bad in ({**row, "via": "cron"}, {**row, "state": "sleeping"}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t).values(bad))
        conn.execute(insert(t).values({**row, "requested_by": ids["user"]}))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(t).values({**row, "state": "running"}))
        conn.execute(insert(t).values({**row, "state": "done", "asked_weight": 0.5}))
    assert query(hub_db, select(t.c.state, t.c.asked_weight).order_by(t.c.id)) == [("measuring", None), ("done", 0.5)]
    move_to(hub_db, "0181", down=True)
    assert "kg_optimize_runs" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0182") :]


def _ended_run(ids, worker_id: int, state: str, **extra):
    """The INSERT of an author run of the seeded user that ``worker_id`` claimed and that ended ``state``, with
    ``extra``, returning its id."""
    ended = {"worker_id": worker_id, "leased_at": func.now(), "finished_at": func.now(), "state": state}
    return _author_run(ids, **ended, **({"error": "it stopped"} if state == "failed" else {}), **extra)


def _usage_event(run_id: int, seq: int, usage: dict, amount: float | None = None):
    """The INSERT of a usage_update event of ``run_id``, as ``runtimes.common.usage_update`` makes its body."""
    body = {"usage": usage} | ({"cost": {"amount": amount, "currency": "USD"}} if amount is not None else {})
    return insert(hub_tables.run_events).values(run_id=run_id, seq=seq, kind="usage_update", body=body)


def test_0183_backfills_the_usage_of_runs_the_reaper_ended_from_their_events_and_writes_only_nulls(hub_db):
    move_to(hub_db, "0182")
    r = hub_tables.runs
    own = {"input_tokens": 1, "total_cost_usd": 0.25}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        worker = one(conn, _worker_row(ids, ids["token"], "mac-mini", 1))
        lost = one(conn, _ended_run(ids, worker, "lost", session_id="s-lost"))
        failed = one(conn, _ended_run(ids, worker, "failed", usage=own))  # its worker reported it
        done = one(conn, _ended_run(ids, worker, "done"))  # resumed, say: the run after it counts its session
        went_on = one(conn, _ended_run(ids, worker, "lost", session_id="s-on"))
        next_attempt = {"attempt": 2, "parent_run_id": went_on, "session_id": "s-on"}  # it went on in the session
        one(conn, _ended_run(ids, worker, "done", **next_attempt))
        silent = one(conn, _ended_run(ids, worker, "cancelled"))  # no usage_update event
        codex = one(conn, _ended_run(ids, worker, "failed", runtime="codex", requested_runtime="codex"))
        for run_id in (lost, failed, done, went_on):
            conn.execute(_usage_event(run_id, 1, {"input_tokens": 10, "output_tokens": 100}, 1.5))
            conn.execute(_usage_event(run_id, 2, {"input_tokens": 4, "output_tokens": 50, "speed": "standard"}, 4.0))
        conn.execute(_usage_event(codex, 1, {"inputTokens": 300, "cachedInputTokens": 200, "outputTokens": 30}))
    move_to(hub_db, "0183")
    usage = select(r.c.id, r.c.usage).where(r.c.id.in_((lost, failed, done, went_on, silent, codex))).order_by(r.c.id)
    filled = [
        (lost, {"input_tokens": 14, "output_tokens": 150, "total_cost_usd": 4.0}),
        (failed, own),
        (done, None),
        (went_on, None),
        (silent, None),
        (codex, {"input_tokens": 300, "cached_input_tokens": 200, "output_tokens": 30}),
    ]
    assert query(hub_db, usage) == filled
    move_to(hub_db, "0182", down=True)
    assert query(hub_db, usage) == filled, "going back keeps what it wrote"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0183") :]
    assert query(hub_db, usage) == filled, "a second pass changes nothing"


def test_0184_keeps_the_approval_head_of_a_decision_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0183")
    d = hub_tables.decisions
    assert "approval" not in columns(hub_db, "decisions")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        before = one(conn, _decision_row(ids, run_id, "wait-helper"))
    move_to(hub_db, "0184")
    bound = {"pull": "acme/app#12", "head": "a" * 40, "scope": "sha256:" + "0" * 64}
    with live.connect(hub_db) as conn:
        merge = one(conn, _decision_row(ids, run_id, "wait-helper").values(category="merge", approval=bound))
        for bad in ([bound], {"pull": "acme/app#12"}, {"head": 12}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(_decision_row(ids, run_id, "wait-helper").values(category="merge", approval=bad))
    kept = select(d.c.id, d.c.approval).order_by(d.c.id)
    assert query(hub_db, kept) == [(before, None), (merge, bound)], "a decision asked before 0184 has none"
    move_to(hub_db, "0183", down=True)
    assert "approval" not in columns(hub_db, "decisions")
    assert query(hub_db, select(func.count()).select_from(d)) == [(2,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0184") :]


def test_0185_adds_the_model_used_and_the_routing_of_a_run_model_router(hub_db):
    move_to(hub_db, "0184")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        before = one(conn, _author_run(ids))
    move_to(hub_db, "0185")
    assert {"model_used", "routing"} <= columns(hub_db, "runs")
    r = hub_tables.runs
    routing = {"scorer": "haiku", "difficulty": "medium", "scored": False, "model": "sonnet", "cost_usd": None}
    with live.connect(hub_db) as conn:
        after = one(conn, _author_run(ids, model_used="claude-sonnet-5-5", routing=routing))
    read = select(r.c.id, r.c.model_used, r.c.routing).where(r.c.id.in_((before, after))).order_by(r.c.id)
    assert query(hub_db, read) == [(before, None, None), (after, "claude-sonnet-5-5", routing)]
    move_to(hub_db, "0184", down=True)
    assert not {"model_used", "routing"} & columns(hub_db, "runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0185") :]


def test_0187_github_merge_check_keeps_one_check_a_pull_request_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0186")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0187")
    t = hub_tables.merge_checks
    row = {
        "project_id": ids["project"],
        "repo": "shop",
        "number": 7,
        "source_branch": "evo/run-1",
        "base_branch": "main",
        "head_sha": "a" * 40,
    }
    with live.connect(hub_db) as conn:
        for bad in ({**row, "state": "merged"}, {**row, "judge_attempts": -1}):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(t).values(bad))
        conn.execute(insert(t).values(row))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(t).values({**row, "head_sha": "b" * 40}))
        conn.execute(insert(t).values({**row, "number": 8, "state": "passed"}))
    assert query(hub_db, select(t.c.number, t.c.state, t.c.judge_attempts).order_by(t.c.id)) == [
        (7, "judging", 0),
        (8, "passed", 0),
    ]
    move_to(hub_db, "0186", down=True)
    assert "merge_checks" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0187") :]


def test_0188_keeps_one_thread_a_proposal_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0187")
    t = hub_tables
    label = {"level": "internal"}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "harness", "kind": "feature"}
        proposal |= {"title": "A wait helper", "paths": [], "tier": 2, "tier_reasons": ["feature"]}
        proposal |= {"evidence": [], "evidence_count": 1, "draft": {}, "fingerprint": "f" * 64, "label": label}
        first = one(conn, insert(t.proposals).values(proposal).returning(t.proposals.c.id))
        second = one(conn, insert(t.proposals).values(proposal).returning(t.proposals.c.id))
        chat_id = one(
            conn, insert(t.chats).values(title="Triage: demo", created_by=ids["user"]).returning(t.chats.c.id)
        )
        roots = [
            one(
                conn,
                insert(t.chat_messages)
                .values(chat_id=chat_id, seq=seq, body="facts", label=[])
                .returning(t.chat_messages.c.id),
            )
            for seq in (1, 2)
        ]
    move_to(hub_db, "0188")
    threads = t.proposal_threads
    row = {"proposal_id": first, "chat_id": chat_id, "root_message_id": roots[0], "agent_run_id": run_id}
    with live.connect(hub_db) as conn:
        conn.execute(insert(threads).values(row))
        with pytest.raises(errors.UniqueViolation):  # one thread a proposal
            conn.execute(insert(threads).values({**row, "root_message_id": roots[1]}))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):  # one proposal a thread
        conn.execute(insert(threads).values({**row, "proposal_id": second}))
    read = select(threads.c.proposal_id, threads.c.root_message_id, threads.c.agent_run_id)
    assert query(hub_db, read) == [(first, roots[0], run_id)]
    move_to(hub_db, "0187", down=True)
    assert "proposal_threads" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0188") :]


def test_migration_0189_gives_every_agent_a_pool_and_leaves_it_in_legacy(hub_db):
    move_to(hub_db, "0188")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        profile = {"project_id": ids["project"], "handle": "helper", "name": "Helper", "color": "#336699"}
        profile |= {"permissions": {}, "created_by": ids["user"]}
        helper = one(conn, insert(t.agent_profiles).values(profile).returning(t.agent_profiles.c.id))
        gone = one(
            conn,
            insert(t.agent_profiles)
            .values({**profile, "handle": "gone", "deleted_at": datetime.now(UTC)})
            .returning(t.agent_profiles.c.id),
        )
        member = {"owner_id": ids["user"], "name": "agent-ci"}
        conn.execute(insert(t.worker_pools).values(member))
    move_to(hub_db, "0189")
    p = t.worker_pools
    read = select(p.c.name, p.c.agent_id, p.c.owner_id).order_by(p.c.name)
    assert query(hub_db, read) == [
        ("agent-helper", helper, ids["user"]),
        ("pool-ci", None, ids["user"]),
    ]
    assert gone not in {row[1] for row in query(hub_db, read)}
    served = select(t.worker_pool_projects.c.project_id)
    assert query(hub_db, served) == [(ids["project"],)]
    placement = table("agent_profiles", column("handle"), column("placement"), column("id"))
    assert query(hub_db, select(placement.c.handle, placement.c.placement).order_by(placement.c.handle)) == [
        ("gone", "legacy"),
        ("helper", "legacy"),
    ]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 0194 drops the column
        conn.execute(update(placement).values(placement="elsewhere").where(placement.c.id == helper))
    move_to(hub_db, "0188", down=True)
    assert query(hub_db, select(p.c.name)) == [("pool-ci",)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0189") :]


def test_migration_0191_adds_account_pools_and_the_account_pool_of_an_agent(hub_db):
    move_to(hub_db, "0190")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        profile = {"project_id": ids["project"], "handle": "helper", "name": "Helper", "color": "#336699"}
        profile |= {"permissions": {}, "created_by": ids["user"]}
        helper = one(conn, insert(t.agent_profiles).values(profile).returning(t.agent_profiles.c.id))
    move_to(hub_db, "0191")
    pools, members, a = t.account_pools, t.account_pool_members, t.agent_profiles
    assert query(hub_db, select(a.c.account_pool_id).where(a.c.id == helper)) == [(None,)]  # no agent has one yet
    with live.connect(hub_db) as conn:
        pool = one(
            conn,
            insert(pools).values(project_id=ids["project"], name="Main", created_by=ids["user"]).returning(pools.c.id),
        )
        secret = one(
            conn,
            insert(t.secrets)
            .values(
                owner_id=ids["user"],
                name="claude",
                kind="env",
                env_var="CLAUDE_CODE_OAUTH_TOKEN",
                sealed=b"x" * 32,
                nonce=b"n" * 12,
                key_id="0123abcd",
            )
            .returning(t.secrets.c.id),
        )
        conn.execute(insert(members).values(pool_id=pool, secret_id=secret, added_by=ids["user"]))
        conn.execute(update(a).values(account_pool_id=pool).where(a.c.id == helper))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):  # a name once in a project, in any case
        conn.execute(insert(pools).values(project_id=ids["project"], name="MAIN", created_by=ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 1 to 40 characters
        conn.execute(insert(pools).values(project_id=ids["project"], name="x" * 41, created_by=ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):  # a secret in a pool once
        conn.execute(insert(members).values(pool_id=pool, secret_id=secret, added_by=ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):  # a pool in use is not deleted
        conn.execute(delete(pools).where(pools.c.id == pool))
    move_to(hub_db, "0190", down=True)
    assert {"account_pools", "account_pool_members"}.isdisjoint(tables(hub_db))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0191") :]


def test_migration_0192_adds_the_guards_lists_of_a_project(hub_db):
    move_to(hub_db, "0191")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0192")
    terms, targets = t.guard_terms, t.guard_targets
    term = {"project_id": ids["project"], "term": "Northwind", "words": "northwind", "created_by": ids["user"]}
    with live.connect(hub_db) as conn:
        conn.execute(insert(terms).values(term))
        conn.execute(
            insert(targets).values(project_id=ids["project"], pattern="github.com/acme/*", created_by=ids["user"])
        )
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):  # the same words once in a project
        conn.execute(insert(terms).values({**term, "term": "NORTHWIND"}))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # 1 to 200 characters
        conn.execute(insert(terms).values({**term, "term": "x" * 201, "words": "x"}))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # a note of at most 200
        conn.execute(
            insert(targets).values(project_id=ids["project"], pattern="a/b", note="n" * 201, created_by=ids["user"])
        )
    move_to(hub_db, "0191", down=True)
    assert {"guard_terms", "guard_targets"}.isdisjoint(tables(hub_db))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0192") :]


def test_migration_0193_adds_the_run_reach_of_a_user(hub_db):
    move_to(hub_db, "0192")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0193")
    u = t.users
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [([],)]  # nobody reaches more
    with live.connect(hub_db) as conn:
        conn.execute(update(u).values(run_reach=["agents", "workers", "curator"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # the three groups alone
        conn.execute(update(u).values(run_reach=["agents", "secrets"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.NotNullViolation):
        conn.execute(update(u).values(run_reach=None).where(u.c.id == ids["user"]))
    move_to(hub_db, "0192", down=True)
    columns = select(INFO_COLUMNS.c.column_name).where(INFO_COLUMNS.c.table_name == "users")
    assert "run_reach" not in {row[0] for row in query(hub_db, columns)}
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0193") :]


def test_migration_0194_drops_the_placement_and_the_legacy_worker_keys_and_carries_a_named_worker_into_the_pool(hub_db):
    move_to(hub_db, "0193")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        profile = {"project_id": ids["project"], "handle": "helper", "name": "Helper", "color": "#336699"}
        every = {
            axis: {"mode": "all"}
            for axis in ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
        }
        profile |= {"permissions": every, "created_by": ids["user"], "is_default": True}
        helper = one(conn, insert(t.agent_profiles).values(profile).returning(t.agent_profiles.c.id))
        pool = one(
            conn,
            insert(t.worker_pools)
            .values(owner_id=ids["user"], name="agent-helper", agent_id=helper)
            .returning(t.worker_pools.c.id),
        )
        named = one(conn, _worker_row(ids, ids["token"], "named", 1))
        second = insert(t.tokens).values(
            user_id=ids["user"],
            kind="machine",
            token_hash="b" * 64,
            host="pc",
            expires_at=func.now() + timedelta(days=90),
        )
        other = one(conn, _worker_row(ids, one(conn, second.returning(t.tokens.c.id)), "other", 1))
        for worker in (named, other):
            conn.execute(insert(t.worker_projects).values(worker_id=worker, project_id=ids["project"]))
        body = {"worker": "named", "plan_budget_usd": 1}
        charters = table(  # as of 0193, with the worker it names
            "charters",
            *(column(n) for n in ("project_id", "revision", "worker_id", "created_by")),
            column("body", JSONB),
        )
        conn.execute(
            insert(charters).values(
                project_id=ids["project"], revision=1, body=body, worker_id=named, created_by=ids["user"]
            )
        )
        policy = {
            "loop": {"worker": "other", "pool": "x", "labels": ["gpu"], "enabled": True},
            "judge": {"worker": "other"},
        }
        conn.execute(
            insert(t.autonomy_policies).values(
                project_id=ids["project"], revision=1, body=policy, created_by=ids["user"]
            )
        )
    move_to(hub_db, "0194")
    served = select(t.workers.c.name, t.workers.c.pool_id).order_by(t.workers.c.name)
    assert query(hub_db, served) == [("named", pool), ("other", pool)]  # a worker a key named joined the pool
    assert query(hub_db, select(charters.c.body)) == [({"plan_budget_usd": 1},)]
    assert query(hub_db, select(t.autonomy_policies.c.body)) == [({"loop": {"enabled": True}, "judge": {}},)]
    gone = {"placement", "worker_id", "pool_id", "workers"}
    for name in ("agent_profiles", "charters", "schedules", "project_agent_types"):
        assert not gone & columns(hub_db, name)
    move_to(hub_db, "0193", down=True)
    profiles = table("agent_profiles", column("placement"))
    assert query(hub_db, select(profiles.c.placement)) == [("pool",)]
    charters = table("charters", column("worker_id"), column("pool_id"))
    assert query(hub_db, select(charters.c.worker_id, charters.c.pool_id)) == [
        (named, None)
    ]  # the first node of the pool
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0194") :]


def test_migration_0195_gives_each_agent_with_no_pool_its_pool(hub_db):
    move_to(hub_db, "0194")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        base = {"project_id": ids["project"], "color": "#336699", "created_by": ids["user"], "permissions": {}}
        made = {}
        for handle, deleted in (("pooled", False), ("typed", False), ("gone", True)):
            values = {**base, "handle": handle, "name": handle.title()}
            if deleted:
                values["deleted_at"] = func.now()
            made[handle] = one(conn, insert(t.agent_profiles).values(values).returning(t.agent_profiles.c.id))
        pool = insert(t.worker_pools).values(owner_id=ids["user"], name="agent-pooled", agent_id=made["pooled"])
        pooled = one(conn, pool.returning(t.worker_pools.c.id))
    move_to(hub_db, "0195")
    p, pp = t.worker_pools, t.worker_pool_projects
    rows = select(p.c.id, p.c.name, p.c.agent_id, p.c.owner_id).where(p.c.agent_id.is_not(None)).order_by(p.c.name)
    ((kept, *_), (typed, *rest)) = query(hub_db, rows)
    assert kept == pooled  # an agent with a pool keeps it, a deleted one gets none
    assert tuple(rest) == ("agent-typed", made["typed"], ids["user"])
    served = select(pp.c.project_id).where(pp.c.pool_id == typed)
    assert query(hub_db, served) == [(ids["project"],)]
    move_to(hub_db, "0194", down=True)
    assert query(hub_db, select(func.count()).select_from(p).where(p.c.agent_id.is_not(None))) == [(2,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0195") :]


def test_0196_keeps_a_projects_kg_settings_and_their_changes_and_going_back_drops_both(hub_db):
    move_to(hub_db, "0195")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0196")
    settings, changes = hub_tables.kg_settings, hub_tables.kg_settings_changes
    row = {"project_id": ids["project"], "kind": "set", "before": {}, "after": {"bm25_body": 2.0}}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(changes).values({**row, "kind": "edit"}))
        conn.execute(
            insert(settings).values(project_id=ids["project"], overrides={"bm25_body": 2.0}, updated_by=ids["user"])
        )
        first = conn.execute(
            insert(changes).values({**row, "changed_by": ids["user"], "reason": "trial"}).returning(changes.c.id)
        ).scalar()
        conn.execute(
            insert(changes).values({**row, "kind": "undo", "before": row["after"], "after": {}, "undoes": first})
        )
    assert query(hub_db, select(settings.c.overrides)) == [({"bm25_body": 2.0},)]
    assert query(hub_db, select(changes.c.kind, changes.c.undoes).order_by(changes.c.id)) == [
        ("set", None),
        ("undo", first),
    ]
    move_to(hub_db, "0195", down=True)
    assert not {"kg_settings", "kg_settings_changes"} & set(tables(hub_db))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0196") :]


def test_0197_keeps_the_kg_init_runs_one_in_flight_a_project_and_the_lens_going_back_drops_both(hub_db):
    move_to(hub_db, "0196")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0197")
    t = hub_tables
    runs = t.kg_init_runs
    row = {"project_id": ids["project"], "via": "manual", "state": "queued", "why": ["asked"], "body": {}}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(runs).values({**row, "via": "night"}))
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(runs).values({**row, "state": "measuring"}))
    with live.connect(hub_db) as conn:
        conn.execute(insert(runs).values(row))
        with pytest.raises(errors.UniqueViolation):  # one in flight a project
            conn.execute(insert(runs).values({**row, "state": "running"}))
    review = {"kind": "review", "request": None, "state": "queued", "repos": [{"repo": "harness", "branch": None}]}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation):  # a review run with no schedule, from a web session
            conn.execute(_author_run(ids, **review, dispatched_via="web"))
    with live.connect(hub_db) as conn:
        conn.execute(update(runs).values(state="done"))
        conn.execute(insert(runs).values({**row, "via": "first_build"}))
        one(conn, _author_run(ids, **review, dispatched_via="machine"))  # the hub's own kg_init run
        label = {"level": "internal"}
        run_id = one(conn, _author_run(ids))
        proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "kg_init", "kind": "docs"}
        proposal |= {"title": "Read the notes too", "paths": [], "tier": 1, "tier_reasons": ["docs"]}
        proposal |= {"evidence": [], "evidence_count": 1, "draft": {}, "fingerprint": "e" * 64, "label": label}
        conn.execute(insert(t.proposals).values(proposal))
    move_to(hub_db, "0196", down=True)
    assert "kg_init_runs" not in set(tables(hub_db))
    assert query(hub_db, select(func.count()).select_from(t.runs).where(t.runs.c.kind == "review")) == [(0,)]
    assert query(hub_db, select(func.count()).select_from(t.proposals).where(t.proposals.c.lens == "kg_init")) == [(0,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0197") :]


def test_0198_archives_a_project_with_who_did_it_and_going_back_makes_every_project_live(hub_db):
    move_to(hub_db, "0197")
    assert not {"archived_at", "archived_by"} & columns(hub_db, "projects")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0198")
    p = hub_tables.projects
    assert query(hub_db, select(p.c.archived_at, p.c.archived_by)) == [(None, None)], "no project is archived"
    with live.connect(hub_db) as conn:
        conn.execute(update(p).values(archived_at=func.now(), archived_by=ids["user"]))
    for half in ({"archived_by": None}, {"archived_at": None}):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(update(p).values(half))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(update(p).values(archived_by=ids["user"] + 1000))
    move_to(hub_db, "0197", down=True)
    assert not {"archived_at", "archived_by"} & columns(hub_db, "projects")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0198") :]


def test_0199_lets_a_dismissal_name_conflicting_claim_and_going_back_deletes_those(hub_db):
    move_to(hub_db, "0198")
    d = hub_tables.kg_review_dismissals
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        row = {
            "project_id": ids["project"],
            "fingerprint": "r:0123456789abcdef",
            "rule": "possible_duplicate",
            "reason": "two names of one thing, on purpose",
            "dismissed_by": ids["user"],
        }
        conn.execute(insert(d).values(row))
    claim = {**row, "fingerprint": "r:fedcba9876543210", "rule": "conflicting_claim", "reason": "both hold"}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(d).values(claim))
    move_to(hub_db, "0199")
    with live.connect(hub_db) as conn:
        conn.execute(insert(d).values(claim))
        for bad in (
            {**claim, "fingerprint": "r:1", "rule": "whatever"},
            {**claim, "fingerprint": "r:2", "reason": " "},
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(d).values(bad))
    assert query(hub_db, select(d.c.rule).order_by(d.c.rule)) == [("conflicting_claim",), ("possible_duplicate",)]
    move_to(hub_db, "0198", down=True)
    assert query(hub_db, select(d.c.rule)) == [("possible_duplicate",)], "the other dismissals stay"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0199") :]


def test_0200_records_archive_uploads_one_in_flight_per_archive_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0199")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0200")
    u = hub_tables.kg_uploads
    row = {
        "project_id": ids["project"],
        "source": "docs",
        "label": {"level": "internal"},
        "name": "docs.zip",
        "size": 10,
        "sha256": "a" * 64,
        "part_size": 5,
        "state": "uploading",
        "created_by": ids["user"],
    }
    with live.connect(hub_db) as conn:
        conn.execute(insert(u).values({**row, "object_key": "kg-archives/one"}))
    assert query(hub_db, select(u.c.state, u.c.report, u.c.build_id)) == [("uploading", {}, None)]
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(insert(u).values({**row, "object_key": "kg-archives/two"}))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(u).values({**row, "state": "lost", "object_key": "kg-archives/three"}))
    with live.connect(hub_db) as conn:
        conn.execute(update(u).values(state="extracting"))
        conn.execute(insert(u).values({**row, "object_key": "kg-archives/four"}))  # the first is no longer in flight
    move_to(hub_db, "0199", down=True)
    assert "kg_uploads" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0200") :]


def test_0201_names_the_questions_run_of_a_kg_init_run_takes_its_lens_and_going_back_drops_both(hub_db):
    move_to(hub_db, "0200")
    assert "questions_run_id" not in columns(hub_db, "kg_init_runs")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
    move_to(hub_db, "0201")
    t = hub_tables
    init = {"project_id": ids["project"], "via": "manual", "state": "queued", "why": ["asked"], "body": {}}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.kg_init_runs).values({**init, "questions_run_id": run_id}))
    assert query(hub_db, select(t.kg_init_runs.c.questions_run_id)) == [(run_id,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(update(t.kg_init_runs).values(questions_run_id=run_id + 1000))
    label = {"level": "internal"}
    proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "kg_questions", "kind": "docs"}
    proposal |= {"title": "Ask about the guide", "paths": [], "tier": 1, "tier_reasons": ["docs"]}
    proposal |= {"evidence": [], "evidence_count": 1, "draft": {}, "fingerprint": "f" * 64, "label": label}
    with live.connect(hub_db) as conn:
        conn.execute(insert(t.proposals).values(proposal))  # the lens is taken
        conn.execute(t.runs.delete().where(t.runs.c.id == run_id))
    assert query(hub_db, select(t.kg_init_runs.c.questions_run_id)) == [(None,)]  # the run gone: SET NULL
    with live.connect(hub_db) as conn:
        run_id = one(conn, _author_run(ids))
        conn.execute(insert(t.proposals).values({**proposal, "run_id": run_id}))
    move_to(hub_db, "0200", down=True)
    assert "questions_run_id" not in columns(hub_db, "kg_init_runs")
    lens = t.proposals.c.lens == "kg_questions"
    assert query(hub_db, select(func.count()).select_from(t.proposals).where(lens)) == [(0,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(t.proposals).values({**proposal, "run_id": run_id, "fingerprint": "a" * 64}))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0201") :]


def test_0202_lets_a_review_run_name_no_repo_and_going_back_deletes_those(hub_db):
    move_to(hub_db, "0201")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    bare = {"kind": "review", "request": None, "repos": null(), "title": "KG init of demo"}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(_author_run(ids, **bare))
    move_to(hub_db, "0202")
    with live.connect(hub_db) as conn:
        one(conn, _author_run(ids, **bare))
        with pytest.raises(errors.CheckViolation):
            conn.execute(_author_run(ids, kind="step", repos=[{"repo": "harness", "branch": "main"}]))
    move_to(hub_db, "0201", down=True)
    review = hub_tables.runs.c.kind == "review"
    assert query(hub_db, select(func.count()).select_from(hub_tables.runs).where(review)) == [(0,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0202") :]


def test_0203_binds_an_admin_login_to_one_account_and_an_order_to_its_address_and_going_back_drops_both(hub_db):
    move_to(hub_db, "0202")
    assert "admin_login" not in columns(hub_db, "users")
    assert "buyer_address" not in columns(hub_db, "market_orders")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0203")
    u = hub_tables.users
    assert query(hub_db, select(u.c.admin_login).where(u.c.id == ids["user"])) == [(None,)]  # bound at the hub's start
    with live.connect(hub_db) as conn:
        conn.execute(update(u).where(u.c.id == ids["user"]).values(admin_login="octo"))
        other = one(conn, insert(u).values(login="Mona", github_id=2).returning(u.c.id))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(update(u).where(u.c.id == other).values(admin_login="octo"))  # one account a login
    assert "buyer_address" in columns(hub_db, "market_orders")
    move_to(hub_db, "0202", down=True)
    assert "admin_login" not in columns(hub_db, "users")
    assert "buyer_address" not in columns(hub_db, "market_orders")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0203") :]


def test_0204_keeps_the_last_minute_of_plugin_jobs_in_one_row_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0203")
    assert "plugin_cron" not in tables(hub_db)
    move_to(hub_db, "0204")
    cron = hub_tables.plugin_cron
    at = datetime(2026, 11, 4, 9, 30, tzinfo=UTC)
    live.sql(hub_db, insert(cron).values(fired_through=at))
    assert query(hub_db, select(cron.c.id, cron.c.fired_through)) == [(1, at)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(cron).values(id=2, fired_through=at))  # one row
    move_to(hub_db, "0203", down=True)
    assert "plugin_cron" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0204") :]


def test_0207_keeps_answer_jobs_and_their_questions_once_each_and_going_back_drops_both(hub_db):
    move_to(hub_db, "0206")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    move_to(hub_db, "0207")
    j, a = hub_tables.kg_answer_jobs, hub_tables.kg_answers
    job = {
        "project_id": ids["project"],
        "created_by": ids["user"],
        "digest": "d" * 64,
        "questions": 2,
        "batch_size": 50,
    }
    with live.connect(hub_db) as conn:
        job_id = one(conn, insert(j).values({**job, "state": "running"}).returning(j.c.id))
        conn.execute(insert(a), [{"job_id": job_id, "position": n, "qid": f"q{n}", "question": "?"} for n in range(2)])
    assert query(hub_db, select(j.c.state, j.c.runs, j.c.run_id)) == [("running", 0, None)]
    assert query(hub_db, select(a.c.qid, a.c.evidence, a.c.answer).order_by(a.c.position)) == [
        ("q0", [], None),
        ("q1", [], None),
    ]
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(insert(a).values(job_id=job_id, position=2, qid="q0", question="?"))  # an id once a job
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(j).values({**job, "state": "lost"}))
    with live.connect(hub_db) as conn:
        conn.execute(delete(j).where(j.c.id == job_id))
    assert query(hub_db, select(func.count()).select_from(a)) == [(0,)]  # a job's questions go with it
    move_to(hub_db, "0206", down=True)
    assert not {"kg_answer_jobs", "kg_answers"} & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0207") :]


@pytest.mark.wall_clock
@pytest.mark.parametrize(
    ("limits", "error"),
    [
        ({"lock_timeout": 0.5, "statement_timeout": 60.0}, errors.LockNotAvailable),
        ({"lock_timeout": 60.0, "statement_timeout": 0.5}, errors.QueryCanceled),
    ],
)
def test_migration_lock_timeout_and_statement_timeout_bound_a_revision_blocked_behind_a_lock(
    hub_db, monkeypatch, limits, error
):
    move_to(hub_db, "0203")
    monkeypatch.setattr(hub_migrate, "REVISION_TIMEOUTS", limits)
    with live.engine(hub_db).connect() as holder:  # a long transaction holding the row every revision updates
        holder.execute(select(ALEMBIC_VERSION.c.version_num).with_for_update())
        started = time.monotonic()
        with pytest.raises(OperationalError) as raised:
            hub_migrate.migrate(hub_db.dsn)
        assert isinstance(raised.value.orig, error)
        assert time.monotonic() - started < 15  # instead of waiting for the holder as long as it holds
        holder.rollback()
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [("0203",)]  # the revision rolled back
    assert "plugin_cron" not in tables(hub_db)
    assert hub_migrate.migrate(hub_db.dsn).after == (HEAD,)  # once the holder is gone it goes through


def test_migration_0208_lets_releases_into_the_run_reach_and_going_back_takes_it_out(hub_db):
    move_to(hub_db, "0207")
    u = hub_tables.users
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(update(u).values(run_reach=["agents", "curator"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # not yet a group
        conn.execute(update(u).values(run_reach=["releases"]).where(u.c.id == ids["user"]))
    move_to(hub_db, "0208")
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [(["agents", "curator"],)]
    with live.connect(hub_db) as conn:
        conn.execute(update(u).values(run_reach=["agents", "releases"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(u).values(run_reach=["releases", "secrets"]).where(u.c.id == ids["user"]))
    move_to(hub_db, "0207", down=True)
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [(["agents"],)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(u).values(run_reach=["releases"]).where(u.c.id == ids["user"]))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0208") :]


def test_migration_0209_lets_answers_into_the_run_reach_and_going_back_takes_it_out(hub_db):
    move_to(hub_db, "0208")
    u = hub_tables.users
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(update(u).values(run_reach=["agents", "releases"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # not yet a group
        conn.execute(update(u).values(run_reach=["answers"]).where(u.c.id == ids["user"]))
    move_to(hub_db, "0209")
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [(["agents", "releases"],)]
    with live.connect(hub_db) as conn:
        conn.execute(update(u).values(run_reach=["releases", "answers"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(u).values(run_reach=["answers", "secrets"]).where(u.c.id == ids["user"]))
    move_to(hub_db, "0208", down=True)
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [(["releases"],)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(u).values(run_reach=["answers"]).where(u.c.id == ids["user"]))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0209") :]


def test_migration_0223_lets_runs_into_the_run_reach_and_going_back_takes_it_out(hub_db):
    move_to(hub_db, "0222")
    u = hub_tables.users
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(update(u).values(run_reach=["agents", "answers"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # not yet a group
        conn.execute(update(u).values(run_reach=["runs"]).where(u.c.id == ids["user"]))
    move_to(hub_db, "0223")
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [(["agents", "answers"],)]
    with live.connect(hub_db) as conn:
        conn.execute(update(u).values(run_reach=["answers", "runs"]).where(u.c.id == ids["user"]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(u).values(run_reach=["runs", "secrets"]).where(u.c.id == ids["user"]))
    move_to(hub_db, "0222", down=True)
    assert query(hub_db, select(u.c.run_reach).where(u.c.id == ids["user"])) == [(["answers"],)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(u).values(run_reach=["runs"]).where(u.c.id == ids["user"]))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0223") :]


def test_migration_0224_grants_tasks_write_and_docs_write_and_going_back_takes_them_from_every_grant(hub_db):
    move_to(hub_db, "0223")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="lumen-qa", publisher="acme").returning(t.plugins.c.id))
        conn.execute(_plugin_version(plugin_id, ids["user"]))
        granted = {"project_id": ids["project"], "plugin_id": plugin_id, "enabled_by": ids["user"]}
        granted |= {"granted_by": ids["user"], "permissions": ["runs:dispatch"]}
        conn.execute(insert(t.project_plugins).values(granted))
    for permission in ("tasks:write", "docs:write"):  # 0223 knows neither
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(update(t.project_plugins).values(permissions=["runs:dispatch", permission]))
    move_to(hub_db, "0224")
    wanted = ["runs:dispatch", "tasks:write", "docs:write"]
    with live.connect(hub_db) as conn:
        conn.execute(update(t.project_plugins).values(permissions=wanted))
    assert query(hub_db, select(t.project_plugins.c.permissions)) == [(wanted,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(t.project_plugins).values(permissions=["docs:delete"]))
    move_to(hub_db, "0223", down=True)
    assert query(hub_db, select(t.project_plugins.c.permissions)) == [(["runs:dispatch"],)], "both go from grants"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0224") :]


def test_migration_0225_gives_srs_findings_their_choices_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0224")
    s = hub_tables.srs
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        document = {"project_id": ids["project"], "slug": "demo-shop", "title": "Demo shop", "created_by": ids["user"]}
        doc = one(conn, insert(s.documents).values(**document, label={"level": "internal"}).returning(s.documents.c.id))
        version = {"document_id": doc, "number": 1, "author_id": ids["user"], "content_sha256": "a" * 64}
        version_id = one(conn, insert(s.versions).values(**version).returning(s.versions.c.id))
    found = {"document_id": doc, "version_id": version_id, "kind": "contradiction", "level": "decide"}
    found |= {"summary": "Two limits", "label": {"level": "internal"}, "sources": [{"kind": "code", "ref": "X"}]}
    with live.connect(hub_db) as conn:
        conn.execute(insert(s.findings).values(found))
    move_to(hub_db, "0225")
    assert query(hub_db, select(s.findings.c.options)) == [([],)], "a finding recorded before offers no choice"
    with live.connect(hub_db) as conn:
        conn.execute(insert(s.findings).values(**found, options=["Keep 3", "Take 5"]))
        for wrong in ({"a": "b"}, ["a", "b", "c", "d", "e"]):
            with pytest.raises(errors.CheckViolation):
                conn.execute(insert(s.findings).values(**found, options=wrong))
    move_to(hub_db, "0224", down=True)
    assert "options" not in columns(hub_db, "srs_findings")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0225") :]


def test_0230_counts_the_tries_a_plugin_put_off_within_its_attempts_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0229")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="sandbox", publisher="acme").returning(t.plugins.c.id))
        delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "kind": "run.state", "contribution": "runs"}
        conn.execute(insert(t.plugin_deliveries).values(**delivery, payload={"run_id": 1}, attempts=3))
    move_to(hub_db, "0230")
    d = t.plugin_deliveries
    assert query(hub_db, select(d.c.attempts, d.c.put_off)) == [(3, 0)], "a try before put off nothing"
    with live.connect(hub_db) as conn:
        conn.execute(update(d).values(put_off=3))
        for wrong in (4, -1):
            with pytest.raises(errors.CheckViolation):
                conn.execute(update(d).values(put_off=wrong))
    move_to(hub_db, "0229", down=True)
    assert "put_off" not in columns(hub_db, "plugin_deliveries")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0230") :]


def test_0231_notes_when_the_bus_carried_a_plugin_delivery_null_before_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0230")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="sandbox", publisher="acme").returning(t.plugins.c.id))
        delivery = {"plugin_id": plugin_id, "project_id": ids["project"], "kind": "run.state", "contribution": "runs"}
        conn.execute(insert(t.plugin_deliveries).values(**delivery, payload={"run_id": 1}))
    move_to(hub_db, "0231")
    d = t.plugin_deliveries
    assert query(hub_db, select(d.c.published_at)) == [(None,)], "a delivery made before was never carried"
    move_to(hub_db, "0230", down=True)
    assert "published_at" not in columns(hub_db, "plugin_deliveries")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0231") :]


def test_0234_takes_work_chats_and_the_columns_that_name_them_and_going_back_makes_them_group_chats(hub_db):
    move_to(hub_db, "0233")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        with pytest.raises(errors.CheckViolation):  # 0233 knows group, direct and settle chats alone
            conn.execute(insert(t.chats).values(title="Work: fix", created_by=ids["user"], kind="work"))
    move_to(hub_db, "0234")
    for relation, name in (
        ("system_traces", "work_chat_id"),
        ("chat_messages", "copied_from_id"),
        ("decisions", "awaits_run_id"),
    ):
        assert name in columns(hub_db, relation)
    with live.connect(hub_db) as conn:
        work = one(
            conn, insert(t.chats).values(title="Work: fix", created_by=ids["user"], kind="work").returning(t.chats.c.id)
        )
        with pytest.raises(errors.CheckViolation):  # a work chat names no person, as a group chat
            conn.execute(
                insert(t.chats).values(title="w", created_by=ids["user"], kind="work", direct_user_id=ids["user"])
            )
    move_to(hub_db, "0233", down=True)
    c = t.chats
    assert query(hub_db, select(c.c.kind).where(c.c.id == work)) == [("group",)]
    assert "work_chat_id" not in columns(hub_db, "system_traces")
    assert "copied_from_id" not in columns(hub_db, "chat_messages")
    assert "awaits_run_id" not in columns(hub_db, "decisions")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0234") :]


def test_0235_gives_traces_the_work_and_its_card_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0234")
    work = {"title", "goal", "done_when", "card_message_id", "card_state"}
    assert not work & columns(hub_db, "system_traces")
    move_to(hub_db, "0235")
    assert work <= columns(hub_db, "system_traces")
    move_to(hub_db, "0234", down=True)
    assert not work & columns(hub_db, "system_traces")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0235") :]


def test_0236_keeps_the_latest_read_of_a_watched_workflow_run_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0235")
    assert "workflow_run_reads" not in tables(hub_db)
    move_to(hub_db, "0236")
    assert {"project_id", "repo", "run_id", "data", "read_at", "typical_seconds", "typical_read_at"} == columns(
        hub_db, "workflow_run_reads"
    )
    move_to(hub_db, "0235", down=True)
    assert "workflow_run_reads" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0236") :]


def test_0237_gives_traces_the_plan_they_run_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0236")
    plan = {"plan_id", "plan_revision"}
    assert not plan & columns(hub_db, "system_traces")
    move_to(hub_db, "0237")
    assert plan <= columns(hub_db, "system_traces")
    move_to(hub_db, "0236", down=True)
    assert not plan & columns(hub_db, "system_traces")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0237") :]


def test_0238_keeps_a_members_plan_run_choice_per_project_which_goes_with_either_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0238")
    t = hub_tables
    c = t.plan_run_choices
    choice = {"target": "worker", "runtime": "any", "mode": "headless", "timeout_h": 4, "session_per_step": False}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        lumen = insert(t.projects).values(
            name="lumen", levels=["internal"], locations=["any"], default_label={}, created_by=ids["user"]
        )
        project = one(conn, lumen.returning(t.projects.c.id))
        user = one(conn, insert(t.users).values(login="Lumen", github_id=2).returning(t.users.c.id))
        conn.execute(insert(c).values(user_id=ids["user"], project_id=project, **choice))
        conn.execute(insert(c).values(user_id=user, project_id=ids["project"], **choice))
        with pytest.raises(errors.CheckViolation):  # a system target names its system, and only it
            conn.execute(insert(c).values(user_id=user, project_id=project, **choice, system="dev"))
    assert query(hub_db, select(func.count()).select_from(c)) == [(2,)]
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.projects).where(t.projects.c.id == project))
        conn.execute(delete(t.users).where(t.users.c.id == user))
    assert query(hub_db, select(func.count()).select_from(c)) == [(0,)]
    move_to(hub_db, "0237", down=True)
    assert "plan_run_choices" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0238") :]


def test_0239_gives_workers_their_health_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0238")
    assert "health" not in columns(hub_db, "workers")
    move_to(hub_db, "0239")
    assert "health" in columns(hub_db, "workers")
    move_to(hub_db, "0238", down=True)
    assert "health" not in columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0239") :]


def test_0240_makes_the_oldest_system_the_default_and_going_back_drops_the_ops_queue(hub_db):
    move_to(hub_db, "0239")
    systems = table(
        "agent_systems",
        column("id"),
        column("project_id"),
        column("slug", Text),
        column("name", Text),
        column("spec", JSONB),
        column("is_default", Boolean),
    )
    projects = table("projects", column("systems_seeded_at"))
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        for slug in ("first", "second"):
            conn.execute(
                insert(systems).values(
                    project_id=ids["project"], slug=slug, name=slug, spec={"schema": "evo-agent-system/1"}
                )
            )
    move_to(hub_db, "0240")
    found = query(hub_db, select(systems.c.slug, systems.c.is_default).order_by(systems.c.id))
    assert [tuple(row) for row in found] == [("first", True), ("second", False)]
    assert query(hub_db, select(projects.c.systems_seeded_at.is_not(None)))[0][0] is True
    assert {"is_default", "ops_paused_at", "ops_paused_reason"} <= columns(hub_db, "agent_systems")
    move_to(hub_db, "0239", down=True)
    assert "is_default" not in columns(hub_db, "agent_systems")
    assert "systems_seeded_at" not in columns(hub_db, "projects")
    assert not columns(hub_db, "ops_batches")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0240") :]


def test_0241_takes_the_ops_rule_the_thread_of_a_batch_and_the_ops_breaker(hub_db):
    move_to(hub_db, "0240")
    move_to(hub_db, "0241")
    assert {"thread_id", "recurring"} <= columns(hub_db, "ops_batches")
    assert "ops_failures" in columns(hub_db, "agent_systems")
    rule_check = select(func.pg_get_constraintdef(PG_CONSTRAINT.c.oid, type_=Text)).where(
        PG_CONSTRAINT.c.conname == "orchestrator_threads_rule_check"
    )
    check = query(hub_db, rule_check)[0][0]
    assert "'ops'" in check, check
    move_to(hub_db, "0240", down=True)
    assert "thread_id" not in columns(hub_db, "ops_batches")
    assert "ops_failures" not in columns(hub_db, "agent_systems")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0241") :]


def test_0242_takes_the_draft_rule_of_orchestrator_threads(hub_db):
    move_to(hub_db, "0241")
    move_to(hub_db, "0242")
    rule_check = select(func.pg_get_constraintdef(PG_CONSTRAINT.c.oid, type_=Text)).where(
        PG_CONSTRAINT.c.conname == "orchestrator_threads_rule_check"
    )
    assert "'draft'" in query(hub_db, rule_check)[0][0]
    move_to(hub_db, "0241", down=True)
    assert "'draft'" not in query(hub_db, rule_check)[0][0]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0242") :]


def _command_run(ids, **extra):
    """The INSERT of a queued command run of the seeded user in demo, in no repo, returning its id."""
    runs = hub_tables.runs
    row = {"project_id": ids["project"], "dispatched_by": ids["user"], "kind": "command", "request": "make nightly"}
    row |= {"requested_runtime": "any", "runtime": "any", "mode": "headless", "approval": "auto", "timeout_s": 1800}
    return insert(runs).values(row | extra).returning(runs.c.id)


def test_0244_takes_command_runs_of_at_most_240_minutes_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0243")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        with pytest.raises(errors.CheckViolation):  # no command run before 0244
            conn.execute(_command_run(ids))
    move_to(hub_db, "0244")
    with live.connect(hub_db) as conn:
        first = one(conn, _command_run(ids, repos=[{"repo": "harness"}]))
        one(conn, _command_run(ids, attempt=2, parent_run_id=first, timeout_s=14400))
        author = one(conn, _author_run(ids))
        for bad in (
            _command_run(ids, timeout_s=14460),  # runs_command_timeout_check
            _command_run(ids, request=None),  # runs_author_request_check: the command line is its request
            _command_run(ids, plan_id="a-plan"),  # runs_kind_plan_check
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)

    # Going back deletes the command runs, the retry first; the rest stays.
    move_to(hub_db, "0243", down=True)
    assert query(hub_db, select(hub_tables.runs.c.id, hub_tables.runs.c.kind)) == [(author, "author")]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0244") :]


def test_0245_gives_cron_jobs_the_time_they_were_resumed(hub_db):
    move_to(hub_db, "0244")
    assert "resumed_at" not in columns(hub_db, "cron_jobs")
    move_to(hub_db, "0245")
    assert "resumed_at" in columns(hub_db, "cron_jobs")
    move_to(hub_db, "0244", down=True)
    assert "resumed_at" not in columns(hub_db, "cron_jobs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0245") :]


def test_0246_gives_probe_runs_where_their_arms_ran_tip_for_those_with_sessions(hub_db):
    move_to(hub_db, "0245")
    assert "arms_at" not in columns(hub_db, "curator_probe_runs")
    t = hub_tables
    label = {"level": "internal"}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        proposal = {"project_id": ids["project"], "run_id": run_id, "lens": "corrections", "kind": "memory"}
        proposal |= {"title": "Remember the port", "paths": [], "tier": 1, "tier_reasons": ["memory"]}
        proposal |= {"evidence": [], "evidence_count": 1, "draft": {}, "fingerprint": "f" * 64, "label": label}
        proposal_id = one(conn, insert(t.proposals).values(proposal).returning(t.proposals.c.id))
        change = {"project_id": ids["project"], "proposal_id": proposal_id, "tier": 1, "state": "open"}
        change_id = one(conn, insert(t.curator_changes).values(change).returning(t.curator_changes.c.id))
        probe = {"project_id": ids["project"], "change_id": change_id, "repo": "demo", "task": "Add a test"}
        probe |= {"verify": "pytest -q tests/test_x.py", "source": "admin", "label": label}
        probe_id = one(conn, insert(t.curator_probes).values(probe).returning(t.curator_probes.c.id))
        week = {"project_id": ids["project"], "probe_id": probe_id, "change_id": change_id, "k": 1}
        session = [{"arm": "on", "index": 1, "passed": True}]
        for day, model, sessions in (
            (date(2026, 10, 26), "opus", session),  # measured: by a worker that knew only the tip
            (date(2026, 10, 26), "sonnet", []),  # no session yet
        ):
            row = {**week, "week": day, "runtime": "claude-code", "model": model, "sessions": sessions}
            conn.execute(insert(t.curator_probe_runs).values(row))
    move_to(hub_db, "0246")
    pw = t.curator_probe_runs
    assert query(hub_db, select(pw.c.model, pw.c.arms_at).order_by(pw.c.model)) == [("opus", "tip"), ("sonnet", None)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(pw).values(arms_at="elsewhere"))
    with live.connect(hub_db) as conn:
        conn.execute(update(pw).values(arms_at="change").where(pw.c.model == "sonnet"))
    move_to(hub_db, "0245", down=True)
    assert "arms_at" not in columns(hub_db, "curator_probe_runs")
    assert query(hub_db, select(func.count()).select_from(pw)) == [(2,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0246") :]


def test_0247_gives_credential_shares_a_run_for_a_member_alone_and_going_back_revokes_those(hub_db):
    move_to(hub_db, "0246")
    assert "run_id" not in columns(hub_db, "credential_shares")
    t = hub_tables
    sealed = {"sealed": b"s" * 17, "nonce": b"n" * 12, "key_id": "0123abcd"}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        secret = {"owner_id": ids["user"], "name": "deploy-key", "kind": "env", "env_var": "DEPLOY_KEY", **sealed}
        secret_id = one(conn, insert(t.secrets).values(secret).returning(t.secrets.c.id))
        share = {
            "secret_id": secret_id,
            "grantee_kind": "user",
            "grantee_user_id": ids["user"],
            "created_by": ids["user"],
        }
        before = one(conn, insert(t.credential_shares).values(share).returning(t.credential_shares.c.id))
    move_to(hub_db, "0247")
    cs = t.credential_shares
    assert query(hub_db, select(cs.c.id, cs.c.run_id)) == [(before, None)], "every share before lends to every run"
    with live.connect(hub_db) as conn:
        made = insert(cs).values({**share, "run_id": run_id}).returning(cs.c.id)
        for_run = one(conn, made)
        with pytest.raises(errors.CheckViolation):  # a share for one run names one member
            conn.execute(insert(cs).values({**share, "grantee_kind": "all", "grantee_user_id": None, "run_id": run_id}))
    move_to(hub_db, "0246", down=True)
    assert "run_id" not in columns(hub_db, "credential_shares")
    revoked = select(cs.c.id, cs.c.revoked_at.is_not(None)).order_by(cs.c.id)
    assert query(hub_db, revoked) == [(before, False), (for_run, True)], "one for a run would lend to every run"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0247") :]


def test_0248_adds_the_graph_tables_and_going_back_drops_them(hub_db):
    graph = {"kg_corpus_items", "kg_memo_entries", "kg_nodes", "kg_edges", "kg_text_rows", "kg_provenance"}
    graph |= {"kg_asked", "kg_review_rows", "kg_embeddings", "kg_graph_heads", "kg_branches", "kg_branch_ops"}
    move_to(hub_db, "0247")
    assert not graph & tables(hub_db)
    move_to(hub_db, "0248")
    assert graph <= tables(hub_db)
    move_to(hub_db, "0247", down=True)
    assert not graph & tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0248") :]


def test_0248_lets_a_succeeded_build_hold_no_graph_file_and_going_back_fails_those(hub_db):
    """Since 0248 a build keeps its graph in the tables and succeeds with no artifact; a build that did not succeed
    still holds none. Going back fails a succeeded build with no artifact and none pruned from it, which the earlier
    revision cannot read, and keeps a build with a graph file and one pruned."""
    builds = hub_tables.kg_builds
    move_to(hub_db, "0247")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        with_file = one(conn, build(ids["project"], "a" * 64, "sha256:" + "c" * 64))
        pruned = one(conn, build(ids["project"], "b" * 64, "sha256:" + "c" * 64))
        conn.execute(
            update(builds).values(artifact_sha256=None, artifact_pruned_at=func.now()).where(builds.c.id == pruned)
        )
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # before 0248 a success holds a file
        conn.execute(build(ids["project"], None, "sha256:" + "d" * 64))
    move_to(hub_db, "0248")
    with live.connect(hub_db) as conn:
        in_tables = one(conn, build(ids["project"], None, "sha256:" + "d" * 64))
        conn.execute(update(builds).values(artifact_size=None).where(builds.c.id == in_tables))
        for bad in (
            update(builds).values(content_hash=None).where(builds.c.id == in_tables),  # a success is still counted
            insert(builds).values(project_id=ids["project"], status="failed", artifact_sha256="e" * 64),
            insert(builds).values(project_id=ids["project"], status="queued", artifact_pruned_at=func.now()),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(bad)
    move_to(hub_db, "0247", down=True)
    kept = select(builds.c.id, builds.c.status, builds.c.error).order_by(builds.c.id)
    (a, b, c) = query(hub_db, kept)
    assert a == (with_file, "succeeded", None) and b == (pruned, "succeeded", None)
    assert c[:2] == (in_tables, "failed") and "tables" in c[2]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0248") :]


def test_0249_lets_a_dismissal_name_the_ontology_rules_and_going_back_deletes_those(hub_db):
    move_to(hub_db, "0248")
    d = hub_tables.kg_review_dismissals
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        row = {
            "project_id": ids["project"],
            "fingerprint": "r:0123456789abcdef",
            "rule": "conflicting_claim",
            "reason": "both hold",
            "dismissed_by": ids["user"],
        }
        conn.execute(insert(d).values(row))
    cycle = {**row, "fingerprint": "r:fedcba9876543210", "rule": "cycle", "reason": "the loop is on purpose"}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(d).values(cycle))
    move_to(hub_db, "0249")
    with live.connect(hub_db) as conn:
        conn.execute(insert(d).values(cycle))
        conn.execute(insert(d).values({**cycle, "fingerprint": "r:1", "rule": "missing_prop"}))
        with pytest.raises(errors.CheckViolation):
            conn.execute(insert(d).values({**cycle, "fingerprint": "r:2", "rule": "whatever"}))
    assert query(hub_db, select(d.c.rule).order_by(d.c.rule)) == [("conflicting_claim",), ("cycle",), ("missing_prop",)]
    move_to(hub_db, "0248", down=True)
    assert query(hub_db, select(d.c.rule)) == [("conflicting_claim",)], "the other dismissals stay"
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0249") :]


def test_0250_takes_any_hop_from_1_and_going_back_sets_a_deeper_hop_to_3(hub_db):
    move_to(hub_db, "0249")
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        chat_id = one(conn, insert(t.chats).values(title="Hops", created_by=ids["user"]).returning(t.chats.c.id))
        message = insert(t.chat_messages).values(chat_id=chat_id, seq=1, body="@reviewer look", label=[])
        message_id = one(conn, message.returning(t.chat_messages.c.id))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(_chat_run(ids, chat_id, message_id, hop=4))
    move_to(hub_db, "0250")
    with live.connect(hub_db) as conn:
        deep = one(conn, _chat_run(ids, chat_id, message_id, hop=40))
        with pytest.raises(errors.CheckViolation):
            conn.execute(_chat_run(ids, chat_id, message_id, hop=0))
    move_to(hub_db, "0249", down=True)
    runs = t.runs
    assert query(hub_db, select(runs.c.hop).where(runs.c.id == deep)) == [(3,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0250") :]


def test_0251_takes_a_stored_200_usd_limit_for_the_old_default_and_sets_none(hub_db):
    move_to(hub_db, "0250")
    systems = table(
        "agent_systems",
        column("id"),
        column("project_id"),
        column("slug", Text),
        column("name", Text),
        column("spec", JSONB),
    )
    revisions = table("agent_system_revisions", column("system_id"), column("revision"), column("spec", JSONB))
    filled = {
        "schema": "evo-agent-system/1",
        "limits": {"trace_usd": 200.0, "daily_usd": 200.0, "ops_daily_usd": 200.0},
    }
    own = {"schema": "evo-agent-system/1", "limits": {"trace_usd": 50.0, "daily_usd": 200.0}}
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        made = {}
        for slug, spec in (("filled", filled), ("own", own), ("bare", {"schema": "evo-agent-system/1"})):
            made[slug] = one(
                conn,
                insert(systems)
                .values(project_id=ids["project"], slug=slug, name=slug, spec=spec)
                .returning(systems.c.id),
            )
        conn.execute(insert(revisions).values(system_id=made["filled"], revision=1, spec=filled))
    move_to(hub_db, "0251")
    found = dict(query(hub_db, select(systems.c.slug, systems.c.spec)))
    assert found["filled"]["limits"] == {"trace_usd": 0, "daily_usd": 0, "ops_daily_usd": 200.0}
    assert found["own"]["limits"] == {"trace_usd": 50.0, "daily_usd": 0}
    assert found["bare"] == {"schema": "evo-agent-system/1"}
    assert query(hub_db, select(revisions.c.spec["limits"]))[0][0] == {
        "trace_usd": 0,
        "daily_usd": 0,
        "ops_daily_usd": 200.0,
    }
    move_to(hub_db, "0250", down=True)
    assert dict(query(hub_db, select(systems.c.slug, systems.c.spec)))["own"]["limits"]["daily_usd"] == 0
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0251") :]


def test_0252_records_the_facts_of_a_run_at_ingest_and_going_back_drops_them(hub_db):
    facts = {"status", "lineage", "epoch", "run_started_at", "run_finished_at", "cursor"}
    move_to(hub_db, "0251")
    assert not facts & columns(hub_db, "kg_ingests")
    move_to(hub_db, "0252")
    assert facts <= columns(hub_db, "kg_ingests") and facts <= columns(hub_db, "kg_pending_runs")
    move_to(hub_db, "0251", down=True)
    assert not facts & columns(hub_db, "kg_ingests") and not facts & columns(hub_db, "kg_pending_runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0252") :]


def test_0253_keeps_the_removals_a_run_held_back_and_the_scopes_it_listed_and_going_back_drops_them(hub_db):
    added = {"held", "listed"}
    move_to(hub_db, "0252")
    assert not added & columns(hub_db, "kg_ingests")
    move_to(hub_db, "0253")
    assert added <= columns(hub_db, "kg_ingests") and added <= columns(hub_db, "kg_pending_runs")
    move_to(hub_db, "0252", down=True)
    assert not added & columns(hub_db, "kg_ingests") and not added & columns(hub_db, "kg_pending_runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0253") :]


def test_0254_keeps_a_projects_vectors_by_text_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0253")
    assert not columns(hub_db, "kg_vector_cache")
    move_to(hub_db, "0254")
    assert columns(hub_db, "kg_vector_cache") == {"project_id", "model", "digest", "vector"}
    move_to(hub_db, "0253", down=True)
    assert not columns(hub_db, "kg_vector_cache")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0254") :]


def test_0256_adds_the_curators_evolutions_and_its_playbooks_retires_and_going_back_drops_them(hub_db):
    move_to(hub_db, "0255")
    new = {"curator_change_repos", "curator_evolve_runs", "curator_evolve_candidates", "curator_evolve_arm_cache"}
    assert not new & tables(hub_db)
    move_to(hub_db, "0256")
    assert new <= tables(hub_db)
    assert {"until_proposal_id", "prompt_exposures"} <= columns(hub_db, "curator_playbook")
    assert "actor" in columns(hub_db, "curator_playbook_deltas")
    move_to(hub_db, "0255", down=True)
    assert not new & tables(hub_db)
    assert not {"until_proposal_id", "prompt_exposures"} & columns(hub_db, "curator_playbook")
    assert "actor" not in columns(hub_db, "curator_playbook_deltas")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0256") :]


def test_0257_takes_evolve_runs_one_active_a_project_and_going_back_deletes_them(hub_db):
    move_to(hub_db, "0256")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        evolve = {"kind": "evolve", "request": None}
        with pytest.raises(errors.CheckViolation):  # no evolve run before 0257
            conn.execute(_command_run(ids, **evolve))
    move_to(hub_db, "0257")
    with live.connect(hub_db) as conn:
        first = one(conn, _command_run(ids, **evolve))  # in no repo, an agent's configuration
        with pytest.raises(errors.UniqueViolation):  # runs_active_evolve_key
            conn.execute(_command_run(ids, **evolve, repos=[{"repo": "harness"}]))
    ended = {"state": "cancelled", "finished_at": func.now()}
    with live.connect(hub_db) as conn:
        with pytest.raises(errors.CheckViolation, match="runs_kind_plan_check"):
            conn.execute(_command_run(ids, **evolve, **ended, plan_id="a-plan"))
    with live.connect(hub_db) as conn:
        one(conn, _command_run(ids, **evolve, **ended, attempt=2, parent_run_id=first))
        author = one(conn, _author_run(ids))

    # Going back deletes the evolve runs, the retry first; the rest stays.
    move_to(hub_db, "0256", down=True)
    assert query(hub_db, select(hub_tables.runs.c.id, hub_tables.runs.c.kind)) == [(author, "author")]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0257") :]


def test_0258_takes_quota_pacing_and_weekly_budgets_and_going_back_moves_pacing_policies_to_round_robin(hub_db):
    """0258 lets a policy name quota-pacing with its two thresholds, gives each account pool a policy and each account
    a weekly budget; going back drops those columns and turns a quota-pacing policy into round-robin."""
    policies = hub_tables.account_policies
    pacing = {"hard_reserve_pct", "five_hour_ceiling_pct"}
    move_to(hub_db, "0257")
    assert not pacing & columns(hub_db, "account_policies")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    mine = {"owner_id": ids["user"], "project_id": ids["project"]}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # before 0258 no policy is quota-pacing
        conn.execute(insert(policies).values(mine | {"strategy": "quota-pacing"}))
    move_to(hub_db, "0258")
    assert pacing <= columns(hub_db, "account_policies")
    assert pacing | {"strategy"} <= columns(hub_db, "account_pools")
    assert {"weekly_budget_usd", "weekly_reset_at"} <= columns(hub_db, "accounts")
    with live.connect(hub_db) as conn:
        conn.execute(insert(policies).values(mine | {"strategy": "quota-pacing", "hard_reserve_pct": 20}))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):  # a reserve is a share of 0 to 100
        conn.execute(update(policies).values(hard_reserve_pct=101))
    move_to(hub_db, "0257", down=True)
    assert not pacing & columns(hub_db, "account_policies") and not pacing & columns(hub_db, "account_pools")
    assert not {"weekly_budget_usd", "weekly_reset_at"} & columns(hub_db, "accounts")
    assert query(hub_db, select(policies.c.strategy)) == [("round-robin",)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0258") :]


def test_0259_keeps_the_channel_an_answer_came_through_and_going_back_drops_it(hub_db):
    """0259 gives decisions answered_via, the kind of channel an answer came through, NULL for the decisions before it
    and for an answer from the web or the CLI; going back drops the column and keeps the answers."""
    d = hub_tables.decisions
    move_to(hub_db, "0258")
    assert "answered_via" not in columns(hub_db, "decisions")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        before = one(conn, _decision_row(ids, run_id, "wait-helper"))
    move_to(hub_db, "0259")
    assert query(hub_db, select(d.c.answered_via).where(d.c.id == before)) == [(None,)]
    answered = {
        "state": "answered",
        "answer_text": "Keep it a week.",
        "answered_by": ids["user"],
        "answered_at": func.now(),
    }
    with live.connect(hub_db) as conn:
        conn.execute(update(d).values(answered | {"answered_via": "telegram"}).where(d.c.id == before))
        with pytest.raises(errors.CheckViolation):  # a channel's kind has 1 to 64 characters
            conn.execute(update(d).values(answered_via="").where(d.c.id == before))
    move_to(hub_db, "0258", down=True)
    assert "answered_via" not in columns(hub_db, "decisions")
    assert query(hub_db, select(d.c.state, d.c.answer_text)) == [("answered", "Keep it a week.")]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0259") :]


def test_0260_gives_agent_types_a_run_floor_null_for_the_default_and_going_back_drops_it(hub_db):
    """0260 gives project_agent_types min_run_usd, the least cap of one run of the type: NULL (the hub's default) for
    every type enabled before it, above 0 when set; going back drops the column and keeps the types."""
    t = hub_tables
    agent_types = t.project_agent_types
    move_to(hub_db, "0259")
    assert "min_run_usd" not in columns(hub_db, "project_agent_types")
    axes = ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        plugin_id = one(conn, insert(t.plugins).values(name="sandbox", publisher="acme").returning(t.plugins.c.id))
        profile_id = one(conn, _profile_row(ids, "keeper", {axis: {"mode": "all"} for axis in axes}))
        row = {"project_id": ids["project"], "plugin_id": plugin_id, "name": "keeper", "profile_id": profile_id}
        row |= {"run_as": ids["user"], "daily_usd": 10.0, "enabled_by": ids["user"]}
        before = one(conn, insert(agent_types).values(row).returning(agent_types.c.id))
    move_to(hub_db, "0260")
    assert query(hub_db, select(agent_types.c.min_run_usd).where(agent_types.c.id == before)) == [(None,)]
    with live.connect(hub_db) as conn:
        conn.execute(update(agent_types).values(min_run_usd=1.5).where(agent_types.c.id == before))
        for bad in (0, -1):  # a floor is above 0
            with pytest.raises(errors.CheckViolation, match="project_agent_types_min_run_usd_check"):
                conn.execute(update(agent_types).values(min_run_usd=bad).where(agent_types.c.id == before))
    assert query(hub_db, select(agent_types.c.min_run_usd)) == [(1.5,)]
    move_to(hub_db, "0259", down=True)
    assert "min_run_usd" not in columns(hub_db, "project_agent_types")
    assert query(hub_db, select(agent_types.c.name, agent_types.c.daily_usd)) == [("keeper", 10.0)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0260") :]


def test_0261_lets_the_inbox_hold_a_whole_answer_and_going_back_cuts_the_longer_bodies(hub_db):
    """0261 bounds run_inbox.body by 32 KiB instead of 8 KiB, an empty body still allowed; going back cuts each longer
    body to its first 2,000 characters before it puts the 8 KiB bound back."""
    t = hub_tables
    inbox = t.run_inbox
    answer = "é" * 6_000  # 12,000 bytes: an asked agent's answer over the old bound
    move_to(hub_db, "0260")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        with pytest.raises(errors.CheckViolation, match="run_inbox_body_check"):
            conn.execute(insert(inbox).values(run_id=run_id, sent_by=ids["user"], body=answer))
    move_to(hub_db, "0261")
    with live.connect(hub_db) as conn:
        for body in (answer, "", "A."):
            conn.execute(insert(inbox).values(run_id=run_id, sent_by=ids["user"], body=body))
        with pytest.raises(errors.CheckViolation, match="run_inbox_body_check"):
            conn.execute(insert(inbox).values(run_id=run_id, sent_by=ids["user"], body="x" * (32 * 1024 + 1)))
    move_to(hub_db, "0260", down=True)
    assert query(hub_db, select(inbox.c.body).order_by(inbox.c.id)) == [("é" * 2_000,), ("",), ("A.",)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0261") :]


def test_0265_gives_decisions_a_label_and_deliveries_their_edits_and_going_back_drops_them(hub_db):
    """0265 gives decisions label, NULL for every decision before it, and notification_deliveries edit_of, withheld
    and settled_at: every delivery before it is settled but those of a decision still open, a notification has one
    first delivery a channel and each delivery at most one edit; going back deletes the edits and drops the columns."""
    t = hub_tables
    d, n, dl, c = t.decisions, t.notifications, t.notification_deliveries, t.notification_channels
    move_to(hub_db, "0264")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run_id = one(conn, _author_run(ids))
        still_open = one(conn, _decision_row(ids, run_id, "wait-helper"))
        closed = one(conn, _decision_row(ids, run_id, "wait-helper"))
        conn.execute(update(d).values(state="cancelled").where(d.c.id == closed))
        channel = one(conn, insert(c).values(user_id=ids["user"], kind="fake").returning(c.c.id))
        notice = {"user_id": ids["user"], "kind": "decision", "project_id": ids["project"], "title": "Asks"}
        sent = {}
        for decision_id in (still_open, closed):
            stored = insert(n).values(**notice, run_id=run_id, decision_id=decision_id).returning(n.c.id)
            notification = one(conn, stored)
            row = {"notification_id": notification, "channel_id": channel, "state": "delivered", "external_id": "m"}
            row |= {"delivered_at": func.now()}
            sent[decision_id] = (notification, one(conn, insert(dl).values(row).returning(dl.c.id)))
    move_to(hub_db, "0265")
    assert query(hub_db, select(d.c.label).order_by(d.c.id)) == [(None,), (None,)]
    settled = select(dl.c.id, dl.c.settled_at.is_not(None), dl.c.edit_of, dl.c.withheld).order_by(dl.c.id)
    assert query(hub_db, settled) == [(sent[still_open][1], False, None, None), (sent[closed][1], True, None, None)]
    notification, first = sent[closed]
    with live.connect(hub_db) as conn:
        conn.execute(update(d).values(label="internal").where(d.c.id == still_open))
        edit = one(
            conn, insert(dl).values(notification_id=notification, channel_id=channel, edit_of=first).returning(dl.c.id)
        )
        with pytest.raises(errors.UniqueViolation):  # a delivery is edited once
            conn.execute(insert(dl).values(notification_id=notification, channel_id=channel, edit_of=first))
        with pytest.raises(errors.UniqueViolation):  # one first delivery a notification and a channel
            conn.execute(insert(dl).values(notification_id=notification, channel_id=channel))
        with pytest.raises(errors.CheckViolation):
            conn.execute(update(dl).values(withheld="secret").where(dl.c.id == first))
        with pytest.raises(errors.CheckViolation):  # a label has 1 to 64 characters
            conn.execute(update(d).values(label="").where(d.c.id == closed))
        conn.execute(update(dl).values(withheld="label").where(dl.c.id == first))
    assert query(hub_db, select(dl.c.edit_of).where(dl.c.id == edit)) == [(first,)]
    move_to(hub_db, "0264", down=True)
    assert "label" not in columns(hub_db, "decisions")
    assert not {"edit_of", "withheld", "settled_at"} & columns(hub_db, "notification_deliveries")
    assert query(hub_db, select(dl.c.id).order_by(dl.c.id)) == [(sent[still_open][1],), (first,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0265") :]


def test_0266_gives_chat_messages_a_guest_author_and_going_back_keeps_their_words_as_the_hubs(hub_db):
    """0266 adds chat_messages.guest_name, 1 to 200 characters, and an author is at most one of a person, an agent and
    a guest; going back keeps a guest's message as the hub's, led by its name where that still fits."""
    from evo_agents.hub import chats

    t = hub_tables
    m = t.chat_messages
    move_to(hub_db, "0265")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        chat_id = one(conn, insert(t.chats).values(title="Guests", created_by=ids["user"]).returning(t.chats.c.id))
        before = one(
            conn,
            insert(m)
            .values(chat_id=chat_id, seq=1, body="mine", label=[], author_user_id=ids["user"])
            .returning(m.c.id),
        )
    move_to(hub_db, "0266")
    assert query(hub_db, select(m.c.guest_name).where(m.c.id == before)) == [(None,)]
    full = "x" * chats.MAX_MESSAGE_BYTES
    with live.connect(hub_db) as conn:
        short = one(
            conn, insert(m).values(chat_id=chat_id, seq=2, body="hello", label=[], guest_name="Ana").returning(m.c.id)
        )
        long = one(
            conn, insert(m).values(chat_id=chat_id, seq=3, body=full, label=[], guest_name="Ana").returning(m.c.id)
        )
    for bad in ({"guest_name": ""}, {"guest_name": "a" * 201}, {"guest_name": "Ana", "author_user_id": ids["user"]}):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(insert(m).values(chat_id=chat_id, seq=4, body="no", label=[], **bad))
    move_to(hub_db, "0265", down=True)
    assert "guest_name" not in columns(hub_db, "chat_messages")
    bodies = select(m.c.id, m.c.body, m.c.author_user_id.is_(None)).where(m.c.chat_id == chat_id).order_by(m.c.id)
    assert query(hub_db, bodies) == [(before, "mine", False), (short, "Ana (guest): hello", True), (long, full, True)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0266") :]


def test_0270_gives_traces_an_outcome_and_a_handled_mark_and_messages_what_they_repeat(hub_db):
    """0270 adds system_traces.outcome (met or not_met), outcome_left, handled_by and handled_at, and
    chat_messages.repeats_id, every one NULL on the rows before it and when the person or the message is deleted;
    going back drops them."""
    t = hub_tables
    s, m = t.system_traces, t.chat_messages
    move_to(hub_db, "0269")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        trace = insert(s).values(project_id=ids["project"], system_slug="review", system_revision=1)
        trace_id = one(conn, trace.returning(s.c.id))
        chat_id = one(conn, insert(t.chats).values(title="Work", created_by=ids["user"]).returning(t.chats.c.id))
        said = insert(m).values(chat_id=chat_id, seq=1, body="the question", label=[], author_user_id=ids["user"])
        question = one(conn, said.returning(m.c.id))
    move_to(hub_db, "0270")
    marks = select(s.c.outcome, s.c.outcome_left, s.c.handled_by, s.c.handled_at).where(s.c.id == trace_id)
    assert query(hub_db, marks) == [(None, None, None, None)]
    assert query(hub_db, select(m.c.repeats_id).where(m.c.id == question)) == [(None,)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(s).where(s.c.id == trace_id).values(outcome="maybe"))
    with live.connect(hub_db) as conn:
        other = one(conn, insert(t.users).values(login="lumen-ana", github_id=2).returning(t.users.c.id))
        mark = {"outcome": "not_met", "outcome_left": "merge the fix", "handled_by": other, "handled_at": func.now()}
        conn.execute(update(s).where(s.c.id == trace_id).values(mark))
        line = insert(m).values(chat_id=chat_id, seq=2, body="asked", label=[], repeats_id=question)
        repeat = one(conn, line.returning(m.c.id))
        conn.execute(delete(t.users).where(t.users.c.id == other))
        conn.execute(delete(m).where(m.c.id == question))
    assert query(hub_db, select(s.c.outcome, s.c.outcome_left, s.c.handled_by).where(s.c.id == trace_id)) == [
        ("not_met", "merge the fix", None)
    ]
    assert query(hub_db, select(m.c.repeats_id).where(m.c.id == repeat)) == [(None,)]
    move_to(hub_db, "0269", down=True)
    assert not {"outcome", "outcome_left", "handled_by", "handled_at"} & columns(hub_db, "system_traces")
    assert "repeats_id" not in columns(hub_db, "chat_messages")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0270") :]


def test_0271_indexes_the_provenance_rows_by_element_and_going_back_drops_it(hub_db):
    """0271 adds kg_provenance_elem_idx (project_id, branch_id, elem_id), by which the api reads the provenance rows a
    build's change note names; going back drops it."""

    def named() -> list[str]:
        defs = select(PG_INDEXES.c.indexdef).where(PG_INDEXES.c.schemaname == "public")
        return [d for (d,) in query(hub_db, defs) if "kg_provenance_elem_idx" in d]

    move_to(hub_db, "0270")
    assert named() == []
    move_to(hub_db, "0271")
    (index,) = named()
    assert index.endswith("ON public.kg_provenance USING btree (project_id, branch_id, elem_id)")
    move_to(hub_db, "0270", down=True)
    assert named() == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0271") :]


def test_0272_gives_active_runs_the_time_of_their_last_event_and_going_back_drops_it(hub_db):
    """0272 adds runs.last_event_at: a run still active takes the time of its last event, a run that ended and a run
    with no event keep it null; going back drops the column."""
    r, e = hub_tables.runs, hub_tables.run_events
    move_to(hub_db, "0271")
    then = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        running = one(conn, _command_run(ids))  # queued, so still active
        ended = one(conn, _command_run(ids, state="cancelled", finished_at=then))
        silent = one(conn, _command_run(ids))
        for run_id in (running, ended):
            for seq, at in ((1, then - timedelta(minutes=5)), (2, then)):
                conn.execute(insert(e).values(run_id=run_id, seq=seq, at=at, kind="system", body={}))
    move_to(hub_db, "0272")
    found = dict(query(hub_db, select(r.c.id, r.c.last_event_at)))
    assert found == {running: then, ended: None, silent: None}
    move_to(hub_db, "0271", down=True)
    assert "last_event_at" not in columns(hub_db, "runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0272") :]


def test_0273_gives_ask_briefs_an_outcome_and_what_is_left(hub_db):
    """0273 adds agent_ask_briefs.outcome (met or not_met) and outcome_left, NULL on the rows before it; going back
    drops them."""
    t = hub_tables
    b = t.agent_ask_briefs
    move_to(hub_db, "0271")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        run = {
            "project_id": ids["project"],
            "kind": "judge",  # a run on no plan: the schema alone is under test
            "dispatched_by": ids["user"],
            "dispatched_via": "machine",
            "requested_runtime": "claude-code",
            "runtime": "claude-code",
            "mode": "headless",
            "approval": "auto",
            "timeout_s": 600,
            "repos": [{"repo": "lumen", "branch": "plan/report"}],
        }
        run_id = one(conn, insert(t.runs).values(run).returning(t.runs.c.id))
        conn.execute(insert(b).values(run_id=run_id, brief={"goal": "find the key"}))
    move_to(hub_db, "0273")
    assert query(hub_db, select(b.c.outcome, b.c.outcome_left).where(b.c.run_id == run_id)) == [(None, None)]
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(b).where(b.c.run_id == run_id).values(outcome="blocked"))
    with live.connect(hub_db) as conn:
        conn.execute(update(b).where(b.c.run_id == run_id).values(outcome="not_met", outcome_left="a credential"))
    assert query(hub_db, select(b.c.outcome, b.c.outcome_left)) == [("not_met", "a credential")]
    move_to(hub_db, "0271", down=True)
    assert not {"outcome", "outcome_left"} & columns(hub_db, "agent_ask_briefs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0271") + 1 :]


def _constraint(db, name: str) -> str | None:
    """The definition of constraint ``name``, or None when no constraint has that name."""
    found = select(func.pg_get_constraintdef(PG_CONSTRAINT.c.oid, type_=Text)).where(PG_CONSTRAINT.c.conname == name)
    rows = query(db, found)
    return rows[0][0] if rows else None


def _index_named(db, name: str) -> list[str]:
    defs = select(PG_INDEXES.c.indexdef).where(PG_INDEXES.c.schemaname == "public")
    return [d for (d,) in query(db, defs) if f" {name} " in d]


def _set(name: str) -> str:
    """The predicate of a partial index on the rows whose column ``name`` is set, as Postgres writes it back."""
    return f"({column(name).is_not(None).compile(dialect=postgresql.dialect())})"


def test_0274_adds_cron_offers_and_quiet_fires_and_going_back_counts_a_quiet_fire_started(hub_db):
    """0274 adds cron_offers and lets cron_fires.outcome be quiet (a NO_REPLY fire); going back makes a quiet fire
    started, as it was before, and drops the table."""
    move_to(hub_db, "0273")
    assert "cron_offers" not in tables(hub_db)
    assert "'quiet'" not in _constraint(hub_db, "cron_fires_outcome_check")
    move_to(hub_db, "0274")
    assert {"chat_id", "root_id", "cron", "state", "job_id", "expires_at"} <= columns(hub_db, "cron_offers")
    assert "'quiet'" in _constraint(hub_db, "cron_fires_outcome_check")
    assert "'open'" in _constraint(hub_db, "cron_offers_state_check")
    move_to(hub_db, "0273", down=True)
    assert "cron_offers" not in tables(hub_db)
    assert "'quiet'" not in _constraint(hub_db, "cron_fires_outcome_check")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0274") :]


def test_0275_indexes_runs_by_the_run_that_spawned_them_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0274")
    assert _index_named(hub_db, "runs_spawned_by_idx") == []
    move_to(hub_db, "0275")
    (index,) = _index_named(hub_db, "runs_spawned_by_idx")
    assert "USING btree (spawned_by_run_id) " in index and index.endswith(_set("spawned_by_run_id"))
    move_to(hub_db, "0274", down=True)
    assert _index_named(hub_db, "runs_spawned_by_idx") == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0275") :]


def test_0276_gives_chat_messages_the_run_whose_turn_they_end_and_going_back_drops_it(hub_db):
    move_to(hub_db, "0275")
    assert "turn_run_id" not in columns(hub_db, "chat_messages")
    move_to(hub_db, "0276")
    assert "turn_run_id" in columns(hub_db, "chat_messages")
    assert "REFERENCES runs(id) ON DELETE SET NULL" in _constraint(hub_db, "chat_messages_turn_run_id_fkey")
    (index,) = _index_named(hub_db, "chat_messages_run_idx")
    assert "(run_id, id)" in index
    move_to(hub_db, "0275", down=True)
    assert "turn_run_id" not in columns(hub_db, "chat_messages")
    assert _index_named(hub_db, "chat_messages_run_idx") == []
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0276") :]


def test_0277_gives_runs_a_follow_up_lets_step_runs_resume_and_going_back_drops_it(hub_db):
    """0277 adds runs.follow_up (reopened or fresh) and lets a step run resume another; going back drops the column
    and the step runs' resume_of_run_id."""
    r = hub_tables.runs
    move_to(hub_db, "0276")
    assert "'step'" not in _constraint(hub_db, "runs_resume_check")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        old = one(conn, _author_run(ids))  # its state is not under test
    move_to(hub_db, "0277")
    assert "'step'" in _constraint(hub_db, "runs_resume_check")
    with live.connect(hub_db) as conn:
        new = one(conn, _author_run(ids, resume_of_run_id=old, follow_up="reopened"))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(r).where(r.c.id == new).values(follow_up="later"))
    assert query(hub_db, select(r.c.resume_of_run_id, r.c.follow_up).where(r.c.id == new)) == [(old, "reopened")]
    (index,) = _index_named(hub_db, "runs_follow_up_idx")
    assert "USING btree (resume_of_run_id) " in index and index.endswith(_set("follow_up"))
    move_to(hub_db, "0276", down=True)
    assert "follow_up" not in columns(hub_db, "runs")
    assert "'step'" not in _constraint(hub_db, "runs_resume_check")
    assert query(hub_db, select(r.c.resume_of_run_id).where(r.c.id == new)) == [(old,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0277") :]


def test_0278_gives_workers_their_machine_and_keeps_machine_samples_and_going_back_drops_them(hub_db):
    """0278 adds workers.machine and the table machine_samples, one row a machine, owner and minute; going back drops
    both."""
    move_to(hub_db, "0277")
    assert "machine" not in columns(hub_db, "workers") and columns(hub_db, "machine_samples") == set()
    move_to(hub_db, "0278")
    assert "machine" in columns(hub_db, "workers")
    assert columns(hub_db, "machine_samples") == {
        "machine",
        "owner_id",
        "minute",
        "heartbeats",
        "worker_ids",
        "cpu_pct",
        "load1",
        "pressure_pct",
        "memory_used_pct",
        "stall_pct",
        "disk_free_gb",
    }
    s, minute = hub_tables.machine_samples, datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    users = hub_tables.users
    with live.connect(hub_db) as conn:
        first, second = (
            one(conn, insert(users).values(login=login, github_id=n).returning(users.c.id))
            for n, login in ((1, "lumen-a"), (2, "lumen-b"))
        )
        conn.execute(insert(s).values(machine="m-0123456789abcdef", owner_id=first, minute=minute, worker_ids=[1]))
        conn.execute(insert(s).values(machine="m-0123456789abcdef", owner_id=second, minute=minute))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(s).values(machine="m-0123456789abcdef", owner_id=first, minute=minute))
    with live.connect(hub_db) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(insert(s).values(machine="m-0123456789abcdef", owner_id=-1, minute=minute))
    assert _index_named(hub_db, "machine_samples_minute_idx")
    move_to(hub_db, "0277", down=True)
    assert "machine" not in columns(hub_db, "workers") and columns(hub_db, "machine_samples") == set()
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0278") :]


def test_0279_keeps_machine_stops_and_lets_members_mute_machine_stopped_and_going_back_drops_them(hub_db):
    """0279 adds the table machine_stops, one row a machine and owner, and lets notification_mutes hold
    machine_stopped; going back deletes those mutes and drops the table."""
    move_to(hub_db, "0278")
    assert columns(hub_db, "machine_stops") == set()
    assert "machine_stopped" not in _constraint(hub_db, "notification_mutes_check")
    move_to(hub_db, "0279")
    assert columns(hub_db, "machine_stops") == {"machine", "owner_id", "state", "opened_at"}
    stops, mutes, users = hub_tables.machine_stops, hub_tables.notification_mutes, hub_tables.users
    at = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    with live.connect(hub_db) as conn:
        owner = one(conn, insert(users).values(login="lumen-a", github_id=1).returning(users.c.id))
        stop = {"machine": "m-0123456789abcdef", "owner_id": owner, "state": "offline", "opened_at": at}
        conn.execute(insert(stops).values(**stop))
        conn.execute(insert(mutes).values(user_id=owner, notice_kind="machine_stopped"))
        conn.execute(insert(mutes).values(user_id=owner, notice_kind="run_outputs"))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(stops).values(**stop))
    move_to(hub_db, "0278", down=True)
    assert columns(hub_db, "machine_stops") == set()
    assert query(hub_db, select(mutes.c.notice_kind)) == [("run_outputs",)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0279") :]


def test_0280_gives_runs_a_cancel_reason_and_who_cancelled_and_going_back_drops_them(hub_db):
    """0280 adds the nullable columns cancel_reason and cancelled_by to runs; going back drops them."""
    move_to(hub_db, "0279")
    assert {"cancel_reason", "cancelled_by"}.isdisjoint(columns(hub_db, "runs"))
    move_to(hub_db, "0280")
    assert {"cancel_reason", "cancelled_by"} <= columns(hub_db, "runs")
    move_to(hub_db, "0279", down=True)
    assert {"cancel_reason", "cancelled_by"}.isdisjoint(columns(hub_db, "runs"))
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0280") :]


def test_0281_keeps_one_open_outage_a_remote_host_and_going_back_drops_the_table(hub_db):
    """0281 adds the table remote_outages, its kinds checked, one open outage a host at most and any number of ended
    ones; going back drops its indexes and the table, and going up again makes them anew."""
    move_to(hub_db, "0280")
    assert columns(hub_db, "remote_outages") == set()
    move_to(hub_db, "0281")
    assert columns(hub_db, "remote_outages") == {
        "id",
        "host",
        "kind",
        "error",
        "since",
        "last_probe_at",
        "probe_error",
        "notified_at",
        "ended_at",
    }
    assert _index_named(hub_db, "remote_outages_open_key") and _index_named(hub_db, "remote_outages_ended_at_idx")
    outages = hub_tables.remote_outages
    host, line = "git.northwind.test", "SSL certificate problem: certificate has expired"
    ended = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    with live.connect(hub_db) as conn:
        first = one(conn, insert(outages).values(host=host, kind="tls", error=line).returning(outages.c.since))
        assert first is not None
        with pytest.raises(errors.UniqueViolation):
            conn.execute(insert(outages).values(host=host, kind="dns", error="Could not resolve host"))
    with live.connect(hub_db) as conn:
        conn.execute(update(outages).where(outages.c.host == host).values(ended_at=ended))
        conn.execute(insert(outages).values(host=host, kind="timeout", error="Connection timed out"))
        conn.execute(insert(outages).values(host="git.lumen.test", kind="other", error="fatal: unable to access"))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(outages).values(host="git.other.test", kind="auth", error="Permission denied"))
    assert sorted(query(hub_db, select(outages.c.host, outages.c.kind))) == [
        ("git.lumen.test", "other"),
        (host, "timeout"),
        (host, "tls"),
    ]
    move_to(hub_db, "0280", down=True)
    assert columns(hub_db, "remote_outages") == set()
    assert not _index_named(hub_db, "remote_outages_open_key")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0281") :]
    assert columns(hub_db, "remote_outages") and _index_named(hub_db, "remote_outages_open_key")


def test_0282_keeps_the_release_check_of_a_schedule_and_going_back_drops_it(hub_db):
    """0282 adds release_schedules.check_command, null on the rows it finds, a non-empty line without a control
    character; going back drops it."""
    move_to(hub_db, "0281")
    s = SCHEDULES_0067
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        schedule = {"project_id": ids["project"], "repo": "evo-agents", "check_at": "06:00", "timezone": "UTC"}
        schedule |= {"target_ref": "nightly", "tag_pattern": "v*", "workflow": "release.yml", "paths": ["uv.lock"]}
        conn.execute(insert(s).values(schedule | {"owner_id": ids["user"], "updated_by": ids["user"]}))
    assert "check_command" not in columns(hub_db, "release_schedules")
    move_to(hub_db, "0282")
    t = hub_tables.release_schedules
    assert query(hub_db, select(t.c.check_command)) == [(None,)]
    with live.connect(hub_db) as conn:
        conn.execute(update(t).values(check_command="python scripts/check.py"))
    for refused in ("", "a\nb", "x" * 501):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(update(t).values(check_command=refused))
    move_to(hub_db, "0281", down=True)
    assert "check_command" not in columns(hub_db, "release_schedules")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0282") :]


def test_0283_keeps_the_pretag_workflow_and_the_ci_of_a_release_branch_and_going_back_drops_them(hub_db):
    """0283 adds release_schedules.pretag_workflow, null on the rows it finds, a workflow file name; release_runs
    gains fixes_run and the CI of its branch before the tag (ci_*), under release_runs_ci_check; going back drops
    them."""
    move_to(hub_db, "0282")
    s = SCHEDULES_0067
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        schedule = {"project_id": ids["project"], "repo": "evo-agents", "check_at": "06:00", "timezone": "UTC"}
        schedule |= {"target_ref": "nightly", "tag_pattern": "v*", "workflow": "release.yml", "paths": ["uv.lock"]}
        conn.execute(insert(s).values(schedule | {"owner_id": ids["user"], "updated_by": ids["user"]}))
    added = {"fixes_run", "ci_state", "ci_since", "ci_run_id", "ci_url", "ci_attempt", "ci_reruns"}
    added |= {"ci_rerun_of_attempt", "ci_started_at", "ci_failures", "ci_problem"}
    assert "pretag_workflow" not in columns(hub_db, "release_schedules")
    assert not added & columns(hub_db, "release_runs")
    move_to(hub_db, "0283")
    t = hub_tables.release_schedules
    assert query(hub_db, select(t.c.pretag_workflow)) == [(None,)]
    assert added <= columns(hub_db, "release_runs")
    assert "ci_state" in _constraint(hub_db, "release_runs_ci_check")
    with live.connect(hub_db) as conn:
        conn.execute(update(t).values(pretag_workflow="ci.yml"))
    for refused in ("", "ci", "../ci.yml", "a b.yml"):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(update(t).values(pretag_workflow=refused))
    move_to(hub_db, "0282", down=True)
    assert "pretag_workflow" not in columns(hub_db, "release_schedules")
    assert not added & columns(hub_db, "release_runs")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0283") :]


def test_0284_counts_the_retries_of_a_release_cycle_and_going_back_drops_them(hub_db):
    """0284 adds release_cycles.retries, a JSON object of the hub's retries per cause, empty by default, under
    release_cycles_retries_check; going back drops it."""
    move_to(hub_db, "0283")
    assert "retries" not in columns(hub_db, "release_cycles")
    move_to(hub_db, "0284")
    assert "retries" in columns(hub_db, "release_cycles")
    assert "jsonb_typeof" in _constraint(hub_db, "release_cycles_retries_check")
    c = table("columns", column("table_name"), column("column_name"), column("column_default"))
    c.schema = "information_schema"
    found = select(c.c.column_default).where(c.c.table_name == "release_cycles", c.c.column_name == "retries")
    assert query(hub_db, found) == [("'{}'::jsonb",)]
    move_to(hub_db, "0283", down=True)
    assert "retries" not in columns(hub_db, "release_cycles")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0284") :]


def test_0285_keeps_the_scrubs_of_a_leaked_value_and_going_back_drops_the_table(hub_db):
    """0285 adds the table secret_scrubs, its states checked and 8 hex digits of the value's SHA-256 at most; going
    back drops its index and the table, and going up again makes them anew."""
    move_to(hub_db, "0284")
    assert columns(hub_db, "secret_scrubs") == set()
    move_to(hub_db, "0285")
    assert columns(hub_db, "secret_scrubs") == {
        "id",
        "project_id",
        "requested_by",
        "value_sha256",
        "counts",
        "kg_build_id",
        "state",
        "sealed",
        "nonce",
        "key_id",
        "sessions",
        "error",
        "created_at",
        "scanned_at",
    }
    assert _index_named(hub_db, "secret_scrubs_project_idx")
    s = hub_tables.secret_scrubs
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        row = {"project_id": ids["project"], "requested_by": ids["user"], "value_sha256": "0a1b2c3d"}
        conn.execute(insert(s).values(row))
    for refused in ({"value_sha256": "0a1b2c3d4e5f"}, {"state": "scrubbed"}):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(insert(s).values(row | refused))
    assert query(hub_db, select(s.c.state, s.c.counts, s.c.sealed)) == [("scanning", {}, None)]
    move_to(hub_db, "0284", down=True)
    assert columns(hub_db, "secret_scrubs") == set()
    assert not _index_named(hub_db, "secret_scrubs_project_idx")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0285") :]
    assert columns(hub_db, "secret_scrubs") and _index_named(hub_db, "secret_scrubs_project_idx")


def test_0286_keeps_the_version_at_nightly_and_since_when_the_hub_runs_behind_and_going_back_drops_them(hub_db):
    """0286 adds hub_nightly.version, behind_since and behind_told_at, null on the row it finds; going back deletes the
    notices hub_behind and drops the columns."""
    added = {"version", "behind_since", "behind_told_at"}
    move_to(hub_db, "0285")
    n = table("hub_nightly", column("id"), column("commit_sha"), column("read_at"))
    with live.connect(hub_db) as conn:
        conn.execute(insert(n).values(id=1, commit_sha="a" * 40, read_at=func.now()))
    assert not added & columns(hub_db, "hub_nightly")
    move_to(hub_db, "0286")
    t = hub_tables.hub_nightly
    assert query(hub_db, select(t.c.version, t.c.behind_since, t.c.behind_told_at)) == [(None, None, None)]
    move_to(hub_db, "0285", down=True)
    assert not added & columns(hub_db, "hub_nightly")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0286") :]


def test_0287_adds_the_pause_of_a_chat_bridge_and_going_back_drops_it(hub_db):
    """0287 adds chat_bridges.paused_at and paused_by, null on the rows it finds (each bridge stays active); going back
    drops them."""
    added = {"paused_at", "paused_by"}
    move_to(hub_db, "0286")
    assert not added & columns(hub_db, "chat_bridges")
    move_to(hub_db, "0287")
    assert added <= columns(hub_db, "chat_bridges")
    move_to(hub_db, "0286", down=True)
    assert not added & columns(hub_db, "chat_bridges")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0287") :]


def test_0288_adds_the_admin_grant_of_an_account_and_going_back_drops_it(hub_db):
    """0288 adds users.admin_granted_at and admin_granted_by, null on the rows it finds (the hub admins stay those of
    the config); going back drops them."""
    added = {"admin_granted_at", "admin_granted_by"}
    move_to(hub_db, "0287")
    assert not added & columns(hub_db, "users")
    move_to(hub_db, "0288")
    assert added <= columns(hub_db, "users")
    move_to(hub_db, "0287", down=True)
    assert not added & columns(hub_db, "users")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0288") :]


def test_0289_keeps_the_requests_to_copy_a_secret_here_and_going_back_drops_the_table(hub_db):
    """0289 adds the table secret_transfers, one token per request; going back drops its indexes and the table, and
    going up again makes them anew."""
    move_to(hub_db, "0288")
    assert columns(hub_db, "secret_transfers") == set()
    move_to(hub_db, "0289")
    assert {"token", "public_key", "sealed_key", "nonce", "key_id", "expires_at", "used_at", "secret_id"} <= columns(
        hub_db, "secret_transfers"
    )
    t = hub_tables.secret_transfers
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        row = {
            "token": "t1",
            "owner_id": ids["user"],
            "name": "LUMEN_KEY",
            "source_url": "https://hub.lumenops.example",
            "public_key": b"\x00" * 32,
            "expires_at": func.now(),
        }
        conn.execute(insert(t).values(row))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(insert(t).values(row))
    move_to(hub_db, "0288", down=True)
    assert columns(hub_db, "secret_transfers") == set()
    assert not _index_named(hub_db, "secret_transfers_token_key")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0289") :]
    assert _index_named(hub_db, "secret_transfers_token_key") and _index_named(hub_db, "secret_transfers_owner_idx")


def test_0290_adds_the_networks_of_a_project_and_of_a_worker_and_going_back_drops_them(hub_db):
    """0290 adds project_networks, a project's networks by name under project_networks_name_check, and
    workers.networks, what the hub kept of a worker's probes of them, [] for every worker; going back drops both."""
    move_to(hub_db, "0289")
    assert not columns(hub_db, "project_networks")
    assert "networks" not in columns(hub_db, "workers")
    move_to(hub_db, "0290")
    assert {"project_id", "name", "targets", "is_default", "updated_by", "updated_at", "unreached_notified_at"} <= set(
        columns(hub_db, "project_networks")
    )
    assert "networks" in columns(hub_db, "workers")
    assert "jsonb_typeof" in _constraint(hub_db, "project_networks_targets_check")
    assert "a-z0-9" in _constraint(hub_db, "project_networks_name_check")
    c = table("columns", column("table_name"), column("column_name"), column("column_default"))
    c.schema = "information_schema"
    found = select(c.c.column_default).where(c.c.table_name == "workers", c.c.column_name == "networks")
    assert query(hub_db, found) == [("'[]'::jsonb",)]
    move_to(hub_db, "0289", down=True)
    assert not columns(hub_db, "project_networks")
    assert "networks" not in columns(hub_db, "workers")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0290") :]


def test_0291_keeps_the_results_of_acceptance_criteria_and_going_back_drops_them(hub_db):
    """0291 adds srs_acceptance_results, one row per result of a use case's acceptance criterion, under
    srs_acceptance_results_check (a passed or failed result carries evidence, a waived one a reason), and reason
    acceptance_gap to the checks of loop_items and loop_item_events; going back drops them."""
    move_to(hub_db, "0290")
    assert "srs_acceptance_results" not in tables(hub_db)
    move_to(hub_db, "0291")
    assert {"criterion", "digest", "words", "outcome", "evidence", "environment", "run_id"} <= columns(
        hub_db, "srs_acceptance_results"
    )
    check = _constraint(hub_db, "srs_acceptance_results_check")
    assert "jsonb_array_length" in check and "waived" in check
    for name in ("loop_items_check", "loop_item_events_check"):
        assert "acceptance_gap" in _constraint(hub_db, name) and "author_question" in _constraint(hub_db, name)
    move_to(hub_db, "0290", down=True)
    assert "srs_acceptance_results" not in tables(hub_db)
    for name in ("loop_items_check", "loop_item_events_check"):
        assert "acceptance_gap" not in _constraint(hub_db, name) and "author_question" in _constraint(hub_db, name)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0291") :]


def test_0292_marks_the_reminder_and_the_reversal_of_a_decision_and_going_back_drops_them(hub_db):
    """0292 adds decisions.reminded_at and decisions.reversed_at, both NULL until the hub reminds the decision or a
    person reverses the hub's answer, and lets decisions_answerer_check take an answer through the autopilot or a
    rule, by nobody; going back drops them and puts 0177's check back."""
    move_to(hub_db, "0291")
    assert {"reminded_at", "reversed_at"}.isdisjoint(columns(hub_db, "decisions"))
    assert "autopilot" not in _constraint(hub_db, "decisions_answerer_check")
    move_to(hub_db, "0292")
    assert {"reminded_at", "reversed_at"} <= set(columns(hub_db, "decisions"))
    held = _constraint(hub_db, "decisions_answerer_check")
    assert all(word in held for word in ("autopilot", "rule", "wait", "credential"))
    move_to(hub_db, "0291", down=True)
    assert {"reminded_at", "reversed_at"}.isdisjoint(columns(hub_db, "decisions"))
    assert "autopilot" not in _constraint(hub_db, "decisions_answerer_check")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0292") :]


def test_0293_adds_merged_decisions_answer_rules_and_the_out_of_scope_reason_and_going_back_drops_them(hub_db):
    """0293 adds decisions.merged_into and decisions.rule_id, the table decision_rules, and the reason out_of_scope of
    the Loop's work items and ledger; going back drops them and puts 0269's reason checks back."""
    move_to(hub_db, "0292")
    assert {"merged_into", "rule_id"}.isdisjoint(columns(hub_db, "decisions"))
    assert not columns(hub_db, "decision_rules")
    assert "out_of_scope" not in _constraint(hub_db, "loop_items_check")
    move_to(hub_db, "0293")
    assert {"merged_into", "rule_id"} <= set(columns(hub_db, "decisions"))
    assert {"category", "question", "option_key", "item_key", "dropped_at"} <= columns(hub_db, "decision_rules")
    assert "out_of_scope" in _constraint(hub_db, "loop_items_check")
    assert "out_of_scope" in _constraint(hub_db, "loop_item_events_check")
    move_to(hub_db, "0292", down=True)
    assert {"merged_into", "rule_id"}.isdisjoint(columns(hub_db, "decisions"))
    assert not columns(hub_db, "decision_rules")
    assert "out_of_scope" not in _constraint(hub_db, "loop_item_events_check")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0293") :]


def test_0294_keeps_rules_of_a_person_a_project_or_a_repo_and_going_back_drops_them(hub_db):
    """0294 adds rules, rule_revisions and rule_recurrences: a rule's scope names its person or its project (and repo),
    never both; a revision's status and content are checked; a project's rules go with it, and a memory a rule was
    made from leaves the link NULL when its row goes. Going back drops the three tables."""
    move_to(hub_db, "0293")
    assert columns(hub_db, "rules") == set()
    move_to(hub_db, "0294")
    assert {"scope", "project_id", "owner_id", "repo", "path", "memory_id", "revision"} <= columns(hub_db, "rules")
    t = hub_tables
    rules, revisions, recurrences = t.rules, t.rule_revisions, t.rule_recurrences
    with live.connect(hub_db) as conn:
        ids = seed(conn)
    made = {"source": "manual", "revision": 1, "created_by": ids["user"]}
    with live.connect(hub_db) as conn:
        personal = one(
            conn,
            insert(rules)
            .values(scope="personal", owner_id=ids["user"], memory_id=ids["memory"], **made)
            .returning(rules.c.id),
        )
        repo = one(
            conn,
            insert(rules)
            .values(scope="repo", project_id=ids["project"], repo="lumen-api", path="src", **made)
            .returning(rules.c.id),
        )
        row = {"revision": 1, "content": "Write PR text in English", "label": {}, "created_by": ids["user"]}
        conn.execute(insert(revisions).values(rule_id=repo, status="active", **row))
        conn.execute(
            insert(recurrences).values(rule_id=repo, number=1, evidence="again, English please", source="chat")
        )
    for wrong in (
        {"scope": "personal", "project_id": ids["project"], "owner_id": ids["user"]},  # a person's and a project's
        {"scope": "project", "project_id": ids["project"], "repo": "lumen-api"},  # a repo outside scope repo
        {"scope": "repo", "project_id": ids["project"]},  # scope repo without a repo
    ):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(insert(rules).values(**wrong, **made))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(revisions).values(rule_id=personal, status="pending", **row))
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.memory_revisions).where(t.memory_revisions.c.memory_id == ids["memory"]))
        conn.execute(delete(t.memories).where(t.memories.c.id == ids["memory"]))
        conn.execute(delete(t.projects).where(t.projects.c.id == ids["project"]))
    assert query(hub_db, select(rules.c.id, rules.c.memory_id)) == [(personal, None)]
    assert query(hub_db, select(func.count()).select_from(recurrences)) == [(0,)]
    move_to(hub_db, "0293", down=True)
    assert not {"rules", "rule_revisions", "rule_recurrences"} & tables(hub_db)


def test_0295_lets_a_guarded_repo_declare_its_language_and_evo_agents_declares_en(hub_db):
    """0295 adds guard_targets.language, en or none, under guard_targets_language_check; the row of evo-agents itself
    gets en and every other row none; going back drops it."""
    move_to(hub_db, "0294")
    g = table("guard_targets", column("id"), column("project_id"), column("pattern"), column("created_by"))
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        for pattern in ("github.com/maycuatroi1/evo-agents", "github.com/acme/*"):
            conn.execute(insert(g).values(project_id=ids["project"], pattern=pattern, created_by=ids["user"]))
    move_to(hub_db, "0295")
    t = hub_tables.guard_targets
    assert dict(query(hub_db, select(t.c.pattern, t.c.language))) == {
        "github.com/maycuatroi1/evo-agents": "en",
        "github.com/acme/*": None,
    }
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(t).values(language="vi"))
    move_to(hub_db, "0294", down=True)
    assert "language" not in columns(hub_db, "guard_targets")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0295") :]


def test_0296_records_the_rules_a_run_loaded_or_cut_and_going_back_drops_them(hub_db):
    """0296 adds rule_loads: one row per run and rule, loaded or cut, gone with its run or its rule; going back drops
    it."""
    move_to(hub_db, "0295")
    assert columns(hub_db, "rule_loads") == set()
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        made = {"source": "manual", "revision": 1, "created_by": ids["user"]}
        rule = one(
            conn, insert(t.rules).values(scope="project", project_id=ids["project"], **made).returning(t.rules.c.id)
        )
        run_id = one(conn, _command_run(ids))
    move_to(hub_db, "0296")
    loads = t.rule_loads
    with live.connect(hub_db) as conn:
        conn.execute(insert(loads).values(run_id=run_id, rule_id=rule, revision=1, outcome="loaded"))
    with live.connect(hub_db) as conn, pytest.raises(errors.UniqueViolation):
        conn.execute(insert(loads).values(run_id=run_id, rule_id=rule, revision=1, outcome="cut"))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(update(loads).values(outcome="skipped"))
    with live.connect(hub_db) as conn:
        conn.execute(delete(t.runs).where(t.runs.c.id == run_id))
    assert query(hub_db, select(func.count()).select_from(loads)) == [(0,)]
    move_to(hub_db, "0295", down=True)
    assert "rule_loads" not in tables(hub_db)
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0296") :]


def test_0297_keeps_what_a_proposed_rule_was_proposed_from_and_going_back_drops_it(hub_db):
    """0297 adds rules.asked_of, evidence and seen_in, and rule_recurrences.project_id, NULL on the rules before it;
    the evidence says something; a person or project gone leaves NULL; going back drops the four columns."""
    move_to(hub_db, "0296")
    assert {"asked_of", "evidence", "seen_in"}.isdisjoint(columns(hub_db, "rules"))
    t = hub_tables
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        made = {"source": "manual", "revision": 1, "created_by": ids["user"]}
        before = one(
            conn, insert(t.rules).values(scope="project", project_id=ids["project"], **made).returning(t.rules.c.id)
        )
    move_to(hub_db, "0297")
    r = t.rules
    assert query(hub_db, select(r.c.asked_of, r.c.evidence, r.c.seen_in).where(r.c.id == before)) == [
        (None, None, None)
    ]
    proposed = {**made, "source": "run", "asked_of": ids["user"], "seen_in": ids["project"]}
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(r).values(scope="project", project_id=ids["project"], evidence="  ", **proposed))
    with live.connect(hub_db) as conn:
        rule = one(
            conn,
            insert(r)
            .values(scope="personal", owner_id=ids["user"], evidence="no, not like that", **proposed)
            .returning(r.c.id),
        )
        conn.execute(
            insert(t.rule_recurrences).values(
                rule_id=rule, number=1, evidence="again", source="run", project_id=ids["project"]
            )
        )
    assert query(hub_db, select(r.c.evidence, r.c.seen_in).where(r.c.id == rule)) == [
        ("no, not like that", ids["project"])
    ]
    move_to(hub_db, "0296", down=True)
    assert {"asked_of", "evidence", "seen_in"}.isdisjoint(columns(hub_db, "rules"))
    assert "project_id" not in columns(hub_db, "rule_recurrences")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0297") :]


def test_0298_moves_procrastinate_to_3_12_with_the_jobs_and_going_back_refuses_while_one_is_queued(hub_db):
    """0298 runs procrastinate's migrations from 3.10.0 to 3.12.0 on a queue holding a job, which keeps it and gets
    lock_mode; run again after a stop between its two autocommit blocks, it ends the same. Going back refuses while a
    job is queued, telling to restore the backup, and on an empty queue loads the schema of 3.10.0 again."""
    jobs = table("procrastinate_jobs", column("id"), column("queue_name"), column("task_name"), column("lock_mode"))
    move_to(hub_db, "0297")
    before = query(hub_db, SNAPSHOT)
    with live.connect(hub_db) as conn:
        job_id = one(conn, insert(jobs).values(queue_name="default", task_name="hub.ping").returning(jobs.c.id))
    move_to(hub_db, "0298")
    assert query(hub_db, select(jobs.c.id, cast(jobs.c.lock_mode, Text))) == [(job_id, "ordered")]
    after = query(hub_db, SNAPSHOT)
    assert any(" procrastinate_jobs_todo_doing_lock_idx_v1 " in detail for what, detail in after if what == "index")
    query(hub_db, update(ALEMBIC_VERSION).values(version_num="0297"))  # stopped after its first autocommit block
    move_to(hub_db, "0298")
    assert query(hub_db, SNAPSHOT) == after
    with pytest.raises(RuntimeError, match="Restore the backup"):
        pg.move(hub_db, "0297", down=True, in_steps=True, keep_queue=True)
    assert query(hub_db, select(ALEMBIC_VERSION.c.version_num)) == [("0298",)]
    query(hub_db, delete(jobs))
    move_to(hub_db, "0297", down=True)
    assert query(hub_db, SNAPSHOT) == before
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0298") :]


def test_0299_lets_a_task_run_resume_another_and_going_back_clears_it(hub_db):
    """0299 lets a task run go on from a parked one (resume_of_run_id); going back clears it on the task runs."""
    r = hub_tables.runs
    move_to(hub_db, "0298")
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        old = one(conn, _task_run(ids, None))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(_task_run(ids, None, resume_of_run_id=old))
    move_to(hub_db, "0299")
    with live.connect(hub_db) as conn:
        new = one(conn, _task_run(ids, None, resume_of_run_id=old))
    move_to(hub_db, "0298", down=True)
    assert query(hub_db, select(r.c.resume_of_run_id).where(r.c.id == new)) == [(None,)]
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0299") :]


def test_0300_keeps_the_tiers_of_chat_channels_and_a_digests_deliveries_and_going_back_drops_them(hub_db):
    """0300 adds notification_preferences.channel_tiers, channel_off_projects and watch, with defaults a row before it
    takes, under a check of their shapes; project_notification_defaults, which goes with its project; and the state
    digest of notification_deliveries, of a delivery on a channel alone. Going back deletes the deliveries kept for a
    digest and drops the rest."""
    move_to(hub_db, "0299")
    assert "channel_tiers" not in columns(hub_db, "notification_preferences")
    t = hub_tables
    p, d = t.notification_preferences, t.notification_deliveries
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(insert(p).values(user_id=ids["user"], hide_details=True))
    move_to(hub_db, "0300")
    assert query(hub_db, select(p.c.channel_tiers, p.c.channel_off_projects, p.c.watch)) == [({}, [], "mine")]
    tiers = {"telegram": {"decision": "now", "northwind_ledger_overdue": "off", "plan_finished": "digest"}}
    for wrong in (
        {"channel_tiers": {"telegram": "now"}},
        {"channel_tiers": {"Telegram!": {}}},
        {"channel_tiers": {"telegram": {"decision": "interrupt"}}},
        {"channel_tiers": ["now"]},
        {"channel_off_projects": ["demo"]},
        {"channel_off_projects": {}},
        {"watch": "everything"},
    ):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(update(p).values(**wrong))
    defaults = t.project_notification_defaults
    with live.connect(hub_db) as conn:
        conn.execute(update(p).values(channel_tiers=tiers, channel_off_projects=[ids["project"]], watch="all"))
        conn.execute(insert(defaults).values(project_id=ids["project"], channel_tiers=tiers, updated_by=ids["user"]))
        channels = t.notification_channels
        channel = one(conn, insert(channels).values(user_id=ids["user"], kind="telegram").returning(channels.c.id))
        n = t.notifications
        notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "plan_finished", "title": "Plan done"}
        notification = one(conn, insert(n).values(**notice).returning(n.c.id))
        conn.execute(insert(d).values(notification_id=notification, channel_id=channel, state="digest"))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(t.project_notification_defaults).values(project_id=ids["project"], channel_tiers=[]))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(d).values(notification_id=notification, state="digest"))  # a digest of no channel
    assert query(hub_db, select(defaults.c.channel_tiers)) == [(tiers,)]
    assert query(hub_db, select(d.c.state)) == [("digest",)]
    move_to(hub_db, "0299", down=True)
    assert {"channel_tiers", "channel_off_projects", "watch"}.isdisjoint(columns(hub_db, "notification_preferences"))
    assert not columns(hub_db, "project_notification_defaults")
    assert query(hub_db, select(d.c.id)) == [], "the delivery kept for a digest goes"
    assert "digest" not in _constraint(hub_db, "notification_deliveries_state_check")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0300") :]


def test_0301_keeps_digest_times_gathering_quiet_channels_and_carried_deliveries_and_going_back_drops_them(hub_db):
    """0301 adds notification_preferences.digest_times, digest_skip_weekend, coalesce_notices and quiet_channels, with
    defaults a row before it takes, under a check of their shapes; notification_channels.digest_slot; and the state
    carried of notification_deliveries, of a delivery on a channel alone, with carried_by, NULL once its carrier goes.
    Going back marks the carried deliveries delivered and drops the rest."""
    move_to(hub_db, "0300")
    assert "digest_times" not in columns(hub_db, "notification_preferences")
    t = hub_tables
    p, c, d, n = t.notification_preferences, t.notification_channels, t.notification_deliveries, t.notifications
    with live.connect(hub_db) as conn:
        ids = seed(conn)
        conn.execute(insert(p).values(user_id=ids["user"], hide_details=True))
        channel = one(conn, insert(c).values(user_id=ids["user"], kind="telegram").returning(c.c.id))
        notice = {"user_id": ids["user"], "kind": "notice", "notice_kind": "plan_finished", "title": "Plan done"}
        first, second = (one(conn, insert(n).values(**notice).returning(n.c.id)) for _ in range(2))
        carrier = one(conn, insert(d).values(notification_id=first, channel_id=channel).returning(d.c.id))
        carried = one(conn, insert(d).values(notification_id=second, channel_id=channel).returning(d.c.id))
    move_to(hub_db, "0301")
    shown = select(p.c.digest_times, p.c.digest_skip_weekend, p.c.coalesce_notices, p.c.quiet_channels)
    assert query(hub_db, shown) == [(None, True, True, None)]
    for wrong in (
        {"digest_times": []},
        {"digest_times": ["8:30"]},
        {"digest_times": ["08:30", 830]},
        {"digest_times": ["08:30"] * 7},
        {"digest_times": {"at": "08:30"}},
        {"quiet_channels": ["Telegram!"]},
        {"quiet_channels": "push"},
    ):
        with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(update(p).values(**wrong))
    with live.connect(hub_db) as conn:
        conn.execute(update(p).values(digest_times=["08:30", "17:30"], quiet_channels=[], coalesce_notices=False))
        conn.execute(update(c).values(digest_slot=datetime(2026, 12, 7, 8, 30)))
        conn.execute(update(d).values(state="carried", carried_by=carrier).where(d.c.id == carried))
    with live.connect(hub_db) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(insert(d).values(notification_id=first, state="carried"))  # carried on no channel
    assert query(hub_db, select(p.c.digest_times, p.c.quiet_channels)) == [(["08:30", "17:30"], [])]
    with live.connect(hub_db) as conn:
        conn.execute(delete(d).where(d.c.id == carrier))
    assert query(hub_db, select(d.c.state, d.c.carried_by)) == [("carried", None)], "its carrier went"
    move_to(hub_db, "0300", down=True)
    assert {"digest_times", "digest_skip_weekend", "coalesce_notices", "quiet_channels"}.isdisjoint(
        columns(hub_db, "notification_preferences")
    )
    assert "digest_slot" not in columns(hub_db, "notification_channels")
    assert "carried_by" not in columns(hub_db, "notification_deliveries")
    assert query(hub_db, select(d.c.state)) == [("delivered",)], "a carried delivery reads delivered"
    assert "carried" not in _constraint(hub_db, "notification_deliveries_state_check")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0301") :]


def test_0303_keeps_why_only_the_owner_answers_a_decision_and_going_back_drops_it(hub_db):
    """0303 adds decisions.owner_only, NULL for a decision asked before it, under a check of the reasons of
    decision_asks; going back drops it."""
    move_to(hub_db, "0302")
    assert "owner_only" not in columns(hub_db, "decisions")
    move_to(hub_db, "0303")
    assert "owner_only" in columns(hub_db, "decisions")
    check = _constraint(hub_db, "decisions_owner_only_check")
    assert all(reason in check for reason in decision_asks.OWNER_ONLY_REASONS), check
    move_to(hub_db, "0302", down=True)
    assert "owner_only" not in columns(hub_db, "decisions")
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0303") :]


def test_0304_keeps_the_decision_a_precedent_answer_came_from_and_going_back_drops_it(hub_db):
    """0304 adds decisions.precedent_id, NULL on every row it finds, and lets decisions_answerer_check take an answer
    through a precedent by nobody; going back drops the column and puts 0292's check back."""
    move_to(hub_db, "0303")
    assert "precedent_id" not in columns(hub_db, "decisions")
    assert "precedent" not in _constraint(hub_db, "decisions_answerer_check")
    move_to(hub_db, "0304")
    assert "precedent_id" in columns(hub_db, "decisions")
    held = _constraint(hub_db, "decisions_answerer_check")
    assert all(word in held for word in ("autopilot", "rule", "precedent", "wait", "credential"))
    move_to(hub_db, "0303", down=True)
    assert "precedent_id" not in columns(hub_db, "decisions")
    held = _constraint(hub_db, "decisions_answerer_check")
    assert "precedent" not in held and "autopilot" in held
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0304") :]


def test_0305_lets_the_orchestrator_answer_a_decision_by_nobody_and_going_back_puts_0304s_check_back(hub_db):
    """0305 lets decisions_answerer_check take an answer the Orchestrator gave in the owner's place, by nobody; going
    back puts 0304's check back."""
    move_to(hub_db, "0304")
    assert "orchestrator" not in _constraint(hub_db, "decisions_answerer_check")
    move_to(hub_db, "0305")
    held = _constraint(hub_db, "decisions_answerer_check")
    words = ("autopilot", "rule", "precedent", "orchestrator", "wait", "credential")
    assert all(word in held for word in words), held
    move_to(hub_db, "0304", down=True)
    held = _constraint(hub_db, "decisions_answerer_check")
    assert "orchestrator" not in held and "precedent" in held, held
    assert pg.migrate_in_steps(hub_db) == ALL[ALL.index("0305") :]


# Expand only: during a rollout the old api runs on the schema the new api just migrated, so upgrade() may add but
# never remove or rename (AGENTS.md, section Migrations). A revision that must carries a module constant
# ``EXPAND_ONLY_EXCEPTION = "<why>"``, and the deploy that holds it takes the recreate path.
VERSIONS = Path(hub_migrate.__file__).parent / "migrations" / "versions"
EXPAND_ONLY_MARK = "EXPAND_ONLY_EXCEPTION"
# Revisions written before the rule, which drop or rename and are not edited to carry the mark. The list is closed: a
# new revision that needs an exception carries EXPAND_ONLY_MARK instead.
GRANDFATHERED = {"0063", "0072", "0176", "0194"}
REMOVING_SQL = re.compile(
    r"\bdrop\s+(table|column)\b|\brename\s+(to|column)\b|\balter\s+table\b[^;]*\brename\b", re.IGNORECASE
)


def _called(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def _kwarg(node: ast.Call, name: str):
    return next((k.value for k in node.keywords if k.arg == name), None)


def _marked(source: str) -> bool:
    """Whether the revision sets EXPAND_ONLY_MARK at module level."""
    return any(
        isinstance(s, ast.Assign) and any(isinstance(t, ast.Name) and t.id == EXPAND_ONLY_MARK for t in s.targets)
        for s in ast.parse(source).body
    )


def _expand_only_breaks(source: str) -> list[str]:
    """What upgrade() of one revision does that the old api cannot live with."""
    if _marked(source):
        return []
    tree = ast.parse(source)
    upgrade = next((s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == "upgrade"), None)
    if upgrade is None:
        return []
    found = []
    for node in ast.walk(upgrade):
        if isinstance(node, ast.Call):
            name = _called(node)
            if name in {"drop_table", "drop_column", "rename_table"}:
                found.append(f"line {node.lineno}: {name}")
            elif name == "alter_column" and _kwarg(node, "new_column_name") is not None:
                found.append(f"line {node.lineno}: alter_column renames a column")
            elif name == "add_column" and len(node.args) >= 2 and isinstance(node.args[1], ast.Call):
                col = node.args[1]
                nullable, default = _kwarg(col, "nullable"), _kwarg(col, "server_default")
                if isinstance(nullable, ast.Constant) and nullable.value is False and default is None:
                    found.append(f"line {node.lineno}: add_column NOT NULL without server_default")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and REMOVING_SQL.search(node.value):
            found.append(f"line {node.lineno}: SQL that drops or renames")
    return found


def test_expand_only_every_upgrade_adds_and_never_removes():
    broken = {}
    for path in sorted(VERSIONS.glob("[0-9]*.py")):
        if path.name[:4] in GRANDFATHERED:
            continue
        if found := _expand_only_breaks(path.read_text()):
            broken[path.name] = found
    assert not broken, f"upgrade() must be expand only, or carry {EXPAND_ONLY_MARK}: {broken}"


@pytest.mark.parametrize(
    "body",
    [
        'op.drop_table("t")',
        'op.drop_column("t", "c")',
        'op.rename_table("a", "b")',
        'op.alter_column("t", "c", new_column_name="d")',
        'op.add_column("t", sa.Column("c", sa.Text(), nullable=False))',
        'op.execute("ALTER TABLE t DROP COLUMN c")',
        'op.execute("alter table t rename column a to b")',
    ],
)
def test_expand_only_refuses_what_the_old_api_cannot_live_with(body):
    assert _expand_only_breaks(f"def upgrade():\n    {body}\n")
    assert _expand_only_breaks(f'{EXPAND_ONLY_MARK} = "why"\ndef upgrade():\n    {body}\n') == []
    assert _expand_only_breaks(f"def downgrade():\n    {body}\n") == []


def test_expand_only_marks_a_revision_that_runs_a_post_migration_of_procrastinate():
    """procrastinate's post migrations drop what its previous release calls, and the check reads no SQL file a revision
    loads: a revision naming one carries EXPAND_ONLY_MARK, so the deploy takes the recreate path."""
    running_post = [p for p in sorted(VERSIONS.glob("[0-9]*.py")) if re.search(r"_\d\d_post_\w+\.sql", p.read_text())]
    assert any(p.name.startswith("0298") for p in running_post)
    unmarked = [p.name for p in running_post if not _marked(p.read_text())]
    assert not unmarked, f"run a post migration of procrastinate without {EXPAND_ONLY_MARK}: {unmarked}"


def test_expand_only_allows_additions():
    ok = (
        'def upgrade():\n    op.add_column("t", sa.Column("c", sa.Text(), nullable=False, server_default=""))\n'
        '    op.add_column("t", sa.Column("d", sa.Text()))\n    op.create_table("n")\n'
    )
    assert _expand_only_breaks(ok) == []
