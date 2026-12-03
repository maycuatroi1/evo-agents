"""The metadata of ``evo_agents.hub.tables.core`` is the schema the migrations make.

Alembic's ``compare_metadata``, comparing types and server defaults, finds no difference on a database migrated to
head, procrastinate's tables aside; the migration environment autogenerates from that metadata and finds nothing to
do. What Alembic compares: tables, columns, types, nullability, server defaults, identities, primary, unique and
foreign keys, and indexes with their columns, expressions and order. What it does not: CHECK constraints, triggers
and the WHERE of a partial index, which the migrations alone hold (``tests.hub.test_migrate`` and
``tests.hub.test_run_tables`` exercise them).
"""

import functools
import gc
import warnings

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import psycopg
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from evo_agents.hub.migrate import alembic_config, migrate
from evo_agents.hub.migrations.owned import PLUGIN_OWNED_TABLES
from evo_agents.hub.plugin.schema import installed_tables
from evo_agents.hub.tables import core as tables
from tests.hub.test_migrate import TABLES

# Alembic compares a generated column's expression as text and warns at the casts Postgres adds to it.
GENERATED_COLUMN_WARNING = "memories.search"


def engine_on(db):
    return create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(db.dsn), poolclass=NullPool)


@functools.cache
def plugin_tables() -> frozenset[str]:
    """The tables crm, pm and marketing keep, with those of the core plugins installed here, read once as ``env.py``
    does: ``installed_tables()`` loads every plugin's metadata, and the filters below run for each table, column,
    index and constraint Alembic reflects (calling it each time took the comparison past the 300 s test timeout on
    the release CI of v0.63.4 and v0.63.6)."""
    return PLUGIN_OWNED_TABLES | installed_tables()


def _plugins(name: str | None) -> bool:
    """A table crm, pm or marketing keeps, or the version table of a core plugin's chain (``alembic_version_<id>``),
    as the migration environment leaves them out (``env.py``), with the tables of the core plugins installed here
    (editorial and okr keep theirs, which their own chains migrate)."""
    return name is not None and (name in plugin_tables() or name.startswith("alembic_version_"))


def include_name(name, type_, parent_names) -> bool:
    if type_ == "table":
        return not (name.startswith("procrastinate_") or _plugins(name))
    return not _plugins(parent_names.get("table_name"))


def include_object(item, name, type_, reflected, compare_to) -> bool:
    table = name if type_ == "table" else getattr(getattr(item, "table", None), "name", None)
    return not _plugins(table)


def hub_tables() -> set[str]:
    """The tables of the hub's metadata that are the hub's own: crm, pm and marketing keep theirs (owned.py)."""
    return set(tables.metadata.tables) - PLUGIN_OWNED_TABLES


def test_the_metadata_holds_the_two_hundred_and_fifty_seven_hub_tables():
    assert hub_tables() == TABLES - pg.QUEUE_TABLES - PLUGIN_OWNED_TABLES
    # the last added: problems, problem_revisions, problem_evidence, intakes, kg_review_dismissals, kg_decisions,
    # kg_decision_events, opportunities (4), retired_project_plugins, worker_pools, worker_pool_projects,
    # worker_join_tokens, provider_accounts, market_sources, plugin_publishers, market_install_requests, push_devices,
    # notification_preferences, today_marks, hub_identity, market_listings, market_bundles, market_orders,
    # market_payouts, market_purchases, docs_documents, docs_versions, docs_images, docs_version_images, chat_bridges,
    # chat_bridge_codes, chat_bridge_messages, plugin_records, plugin_record_leases, srs_delivery, srs_baselines, context_answer_loads, kg_query_labels, kg_eval_sets, kg_semantic, kg_optimize_runs, merge_checks, proposal_threads, account_pools, account_pool_members, guard_terms, guard_targets, kg_uploads, plugin_cron, kg_answer_jobs, kg_answers, kg_entity_map_runs, kg_named_graphs, agent_systems,
    # agent_system_revisions, system_traces, system_spans, agent_ask_briefs, orchestrator_threads,
    # srs_use_case_revisions, srs_use_case_releases, chat_label_shares, workflow_run_reads,
    # plan_run_choices, ops_cursors, ops_batches, ops_items, cron_jobs, cron_fires, the 12 graph tables of 0248 (kg_asked among them), kg_vector_cache, curator_change_repos, curator_evolve_runs, curator_evolve_candidates,
    # curator_evolve_arm_cache, auth_apps, app_identities, member_tasks, project_webhooks, webhook_deliveries,
    # dlp_policies, dlp_counts, machine_samples, machine_stops, remote_outages, secret_scrubs,
    # secret_transfers, project_networks; 271 with the 14 tables of crm,
    # dlp_policies, dlp_counts, machine_samples, machine_stops, remote_outages, rules, rule_revisions,
    # rule_recurrences; 271 with the 14 tables of crm,
    # pm and marketing, whose plugins keep them
    assert len(hub_tables()) == 257
    assert len(PLUGIN_OWNED_TABLES) == 14 and PLUGIN_OWNED_TABLES <= TABLES


def test_the_metadata_matches_the_schema_at_head(hub_db):
    migrate(hub_db.dsn)
    engine = engine_on(hub_db)
    # what earlier tests of this worker left for the collector (an sqlite connection of a knowledge graph) is
    # collected now, so its ResourceWarning is not recorded as one of the comparison's
    gc.collect()
    try:
        with engine.connect() as conn, warnings.catch_warnings(record=True) as warned:
            warnings.simplefilter("always")
            context = MigrationContext.configure(
                conn,
                opts={
                    "compare_type": True,
                    "compare_server_default": True,
                    "include_name": include_name,
                    "include_object": include_object,
                },
            )
            diff = compare_metadata(context, tables.metadata)
    finally:
        engine.dispose()
    assert diff == []
    assert [str(w.message) for w in warned if GENERATED_COLUMN_WARNING not in str(w.message)] == []


@pytest.mark.filterwarnings(f"ignore:Computed default on {GENERATED_COLUMN_WARNING}")
def test_autogenerate_reads_the_metadata_and_finds_nothing_to_do(hub_db):
    migrate(hub_db.dsn)
    config = alembic_config()
    engine = engine_on(hub_db)
    try:
        with engine.connect() as conn:
            config.attributes["connection"] = conn
            command.check(config)  # AutogenerateDiffsDetected on any difference
    finally:
        engine.dispose()
