"""The hub's tables as SQLAlchemy Core metadata, which queries use and Alembic autogenerates from. The migrations
make the schema; ``tests/hub/test_schema_metadata.py`` keeps this equal to it, CHECKs and triggers aside.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    column,
    false,
    func,
    literal,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR

from evo_agents.hub.tables.areas import account_pools as tables_account_pools
from evo_agents.hub.tables.areas import accounts as tables_accounts
from evo_agents.hub.tables.areas import app_sessions as tables_app_sessions
from evo_agents.hub.tables.areas import attachments as tables_attachments
from evo_agents.hub.tables.areas import browser as tables_browser
from evo_agents.hub.tables.areas import context as tables_context
from evo_agents.hub.tables.areas import credentials as tables_credentials
from evo_agents.hub.tables.areas import cron as tables_cron
from evo_agents.hub.tables.areas import curator as tables_curator
from evo_agents.hub.tables.areas import decisions as tables_decisions
from evo_agents.hub.tables.areas import delivery as tables_delivery
from evo_agents.hub.tables.areas import docs as tables_docs
from evo_agents.hub.tables.areas import finding_fixes as tables_finding_fixes
from evo_agents.hub.tables.areas import goals as tables_goals
from evo_agents.hub.tables.areas import guard as tables_guard
from evo_agents.hub.tables.areas import intake as tables_intake
from evo_agents.hub.tables.areas import invites as tables_invites
from evo_agents.hub.tables.areas import kg as tables_kg
from evo_agents.hub.tables.areas import loop as tables_loop
from evo_agents.hub.tables.areas import market as tables_market
from evo_agents.hub.tables.areas import memory_agents as tables_memory_agents
from evo_agents.hub.tables.areas import merge as tables_merge
from evo_agents.hub.tables.areas import night as tables_night
from evo_agents.hub.tables.areas import oauth as tables_oauth
from evo_agents.hub.tables.areas import opportunities as tables_opportunities
from evo_agents.hub.tables.areas import ops as tables_ops
from evo_agents.hub.tables.areas import orchestrator as tables_orchestrator
from evo_agents.hub.tables.areas import org as tables_org
from evo_agents.hub.tables.areas import outputs as tables_outputs
from evo_agents.hub.tables.areas import plugin_notices as tables_plugin_notices
from evo_agents.hub.tables.areas import plugin_pins as tables_plugin_pins
from evo_agents.hub.tables.areas import plugin_records as tables_plugin_records
from evo_agents.hub.tables.areas import plugins as tables_plugins
from evo_agents.hub.tables.areas import pools as tables_pools
from evo_agents.hub.tables.areas import problems as tables_problems
from evo_agents.hub.tables.areas import profiles as tables_profiles
from evo_agents.hub.tables.areas import push as tables_push
from evo_agents.hub.tables.areas import release as tables_release
from evo_agents.hub.tables.areas import rules as tables_rules
from evo_agents.hub.tables.areas import seller as tables_seller
from evo_agents.hub.tables.areas import sessions as tables_sessions
from evo_agents.hub.tables.areas import settings as tables_settings
from evo_agents.hub.tables.areas import signals as tables_signals
from evo_agents.hub.tables.areas import systems as tables_systems
from evo_agents.hub.tables.areas import traces as tables_traces
from evo_agents.hub.tables.areas import triage as tables_triage
from evo_agents.hub.tables.areas import workers as tables_workers
from evo_agents.hub.tables.areas import workspace as tables_workspace
from evo_agents.hub.tables.areas.chats import bridge_tables, chat_tables, share_table
from evo_agents.hub.tables.columns import id_column, sandbox_columns, stamp, when

metadata = MetaData()

RUN_ACTIVE = ("queued", "leased", "running", "interactive", "verifying", "waiting", "review", "parked")
RUN_HELD = ("leased", "running", "interactive", "verifying", "waiting")


users = Table(
    "users",
    metadata,
    id_column(),
    Column("login", Text, nullable=False),
    Column("github_id", BigInteger),
    stamp("created_at"),
    when("last_seen_at"),
    Column("run_reach", ARRAY(Text), nullable=False, server_default="{}"),
    Column("admin_login", Text),
    Column("admin_granted_at", DateTime(timezone=True)),
    Column("admin_granted_by", BigInteger),
    Column("show_sandbox", Boolean, nullable=False, server_default=false()),
    PrimaryKeyConstraint("id", name="users_pkey"),
    ForeignKeyConstraint(["admin_granted_by"], ["users.id"], ondelete="SET NULL", name="users_admin_granted_by_fkey"),
    UniqueConstraint("github_id", name="users_github_id_key"),
)
Index("users_login_key", func.lower(users.c.login), unique=True)  # GitHub logins are case-insensitive
Index("users_admin_login_key", users.c.admin_login, unique=True)

tokens = Table(
    "tokens",
    metadata,
    id_column(),
    Column("user_id", BigInteger, nullable=False),
    Column("kind", Text, nullable=False),
    Column("token_hash", Text, nullable=False),
    Column("host", Text),
    stamp("created_at"),
    when("last_used_at"),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    when("revoked_at"),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="tokens_user_id_fkey"),
    PrimaryKeyConstraint("id", name="tokens_pkey"),
    UniqueConstraint("token_hash", name="tokens_token_hash_key"),
    Index("tokens_user_id_idx", "user_id"),
)

projects = Table(
    "projects",
    metadata,
    id_column(),
    Column("name", Text, nullable=False),
    Column("levels", ARRAY(Text), nullable=False),
    Column("locations", ARRAY(Text), nullable=False),
    Column("default_label", JSONB, nullable=False),
    Column("created_by", BigInteger, nullable=False),
    stamp("created_at"),
    stamp("updated_at"),
    Column("cluster", Text),
    Column("workspace", Text),
    Column("harness_path", Text),
    Column("self_managed", Boolean, nullable=False, server_default=false()),
    Column("trusted_owners", ARRAY(Text), nullable=False, server_default="{}"),
    Column("archived_at", DateTime(timezone=True)),
    Column("archived_by", BigInteger),
    Column("systems_seeded_at", DateTime(timezone=True)),
    *sandbox_columns("projects"),
    ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="projects_created_by_fkey"),
    ForeignKeyConstraint(["archived_by"], ["users.id"], ondelete="RESTRICT", name="projects_archived_by_fkey"),
    CheckConstraint(column("archived_at").is_(None) == column("archived_by").is_(None), name="projects_archived_check"),
    PrimaryKeyConstraint("id", name="projects_pkey"),
    UniqueConstraint("name", name="projects_name_key"),
)

project_repos = Table(
    "project_repos",
    metadata,
    Column("project_id", BigInteger, nullable=False),
    Column("name", Text, nullable=False),
    Column("origin", Text),
    Column("default_branch", Text),
    Column("path", Text),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="project_repos_project_id_fkey"),
    PrimaryKeyConstraint("project_id", "name", name="project_repos_pkey"),
)

project_sinks = Table(
    "project_sinks",
    metadata,
    Column("project_id", BigInteger, nullable=False),
    Column("sink_id", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("clearance", JSONB, nullable=False),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="project_sinks_project_id_fkey"),
    PrimaryKeyConstraint("project_id", "sink_id", name="project_sinks_pkey"),
)
Index(
    "project_sinks_one_hub_key",
    project_sinks.c.project_id,
    unique=True,
    postgresql_where=project_sinks.c.kind == "hub",
)

grants = Table(
    "grants",
    metadata,
    Column("user_id", BigInteger, nullable=False),
    Column("project_id", BigInteger, nullable=False),
    Column("role", Text, nullable=False),
    Column("max_level", Text, nullable=False),
    Column("granted_by", BigInteger, nullable=False),
    stamp("granted_at"),
    ForeignKeyConstraint(["granted_by"], ["users.id"], ondelete="RESTRICT", name="grants_granted_by_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="grants_project_id_fkey"),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="grants_user_id_fkey"),
    PrimaryKeyConstraint("user_id", "project_id", name="grants_pkey"),
    Index("grants_project_id_idx", "project_id"),
)


memories = Table(
    "memories",
    metadata,
    id_column(),
    Column("scope", Text, nullable=False),
    Column("project_id", BigInteger),
    Column("location", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("type", Text, nullable=False),
    Column("owner_id", BigInteger, nullable=False),
    Column("label", JSONB, nullable=False),
    Column("body", Text, nullable=False),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("deleted", Boolean, nullable=False, server_default=false()),
    stamp("created_at"),
    stamp("updated_at"),
    Column("updated_by", BigInteger, nullable=False),
    # Alembic compares a generated column's expression as text, warns at Postgres's casts and cannot alter it anyway
    Column(
        "search",
        TSVECTOR,
        Computed(
            func.to_tsvector(literal("simple", Text), column("name", Text) + " " + column("body", Text)),
            persisted=True,
        ),
    ),
    ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="memories_owner_id_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="memories_project_id_fkey"),
    ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT", name="memories_updated_by_fkey"),
    PrimaryKeyConstraint("id", name="memories_pkey"),
    Index("memories_search_idx", "search", postgresql_using="gin"),
    Index("memories_updated_idx", "updated_at", "id"),
)
Index(
    "memories_personal_key",
    memories.c.owner_id,
    memories.c.location,
    memories.c.name,
    unique=True,
    postgresql_where=memories.c.scope == "personal",
)

memory_revisions = Table(
    "memory_revisions",
    metadata,
    Column("memory_id", BigInteger, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("type", Text, nullable=False),
    Column("label", JSONB, nullable=False),
    Column("body", Text, nullable=False),
    Column("deleted", Boolean, nullable=False),
    Column("actor_id", BigInteger, nullable=False),
    stamp("created_at"),
    ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT", name="memory_revisions_actor_id_fkey"),
    ForeignKeyConstraint(["memory_id"], ["memories.id"], ondelete="CASCADE", name="memory_revisions_memory_id_fkey"),
    PrimaryKeyConstraint("memory_id", "revision", name="memory_revisions_pkey"),
)
tables_memory_agents.memory_agent_tables(memories, memory_revisions)

plans = Table(
    "plans",
    metadata,
    Column("project_id", BigInteger, nullable=False),
    Column("plan_id", Text, nullable=False),
    Column("area", Text, nullable=False),
    Column("label", JSONB, nullable=False),
    Column("body", JSONB, nullable=False),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("digest", Text, nullable=False),
    stamp("created_at"),
    stamp("updated_at"),
    Column("updated_by", BigInteger, nullable=False),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="plans_project_id_fkey"),
    ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT", name="plans_updated_by_fkey"),
    PrimaryKeyConstraint("project_id", "plan_id", name="plans_pkey"),
)

plan_revisions = Table(
    "plan_revisions",
    metadata,
    Column("project_id", BigInteger, nullable=False),
    Column("plan_id", Text, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("area", Text, nullable=False),
    Column("label", JSONB, nullable=False),
    Column("body", JSONB, nullable=False),
    Column("digest", Text, nullable=False),
    Column("summary", Text, nullable=False, server_default=""),
    Column("actor_id", BigInteger, nullable=False),
    stamp("created_at"),
    Column("run_id", BigInteger),
    ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT", name="plan_revisions_actor_id_fkey"),
    ForeignKeyConstraint(  # runs name a revision of their plan too: created after both tables
        ["run_id"], ["runs.id"], ondelete="SET NULL", name="plan_revisions_run_id_fkey", use_alter=True
    ),
    ForeignKeyConstraint(
        ["project_id", "plan_id"],
        ["plans.project_id", "plans.plan_id"],
        ondelete="CASCADE",
        name="plan_revisions_project_id_plan_id_fkey",
    ),
    PrimaryKeyConstraint("project_id", "plan_id", "revision", name="plan_revisions_pkey"),
)

skills = Table(
    "skills",
    metadata,
    id_column(),
    Column("scope", Text, nullable=False),
    Column("project_id", BigInteger),
    Column("name", Text, nullable=False),
    Column("created_by", BigInteger, nullable=False),
    stamp("created_at"),
    Column("audience", Text, nullable=False, server_default="everyone"),
    ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="skills_created_by_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="skills_project_id_fkey"),
    PrimaryKeyConstraint("id", name="skills_pkey"),
)
Index("skills_global_key", func.lower(skills.c.name), unique=True, postgresql_where=skills.c.scope == "global")
Index(
    "skills_project_key",
    skills.c.project_id,
    func.lower(skills.c.name),
    unique=True,
    postgresql_where=skills.c.scope == "project",
)

skill_versions = Table(
    "skill_versions",
    metadata,
    Column("skill_id", BigInteger, nullable=False),
    Column("version", Integer, nullable=False),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("sha256", Text, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("r2_key", Text, nullable=False),
    Column("source_repo", Text),
    Column("source_commit", Text),
    Column("published_by", BigInteger, nullable=False),
    stamp("published_at"),
    ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="RESTRICT", name="skill_versions_published_by_fkey"),
    ForeignKeyConstraint(["skill_id"], ["skills.id"], ondelete="CASCADE", name="skill_versions_skill_id_fkey"),
    PrimaryKeyConstraint("skill_id", "version", name="skill_versions_pkey"),
)


audit = Table(
    "audit",
    metadata,
    id_column(),
    stamp("at"),
    Column("actor_id", BigInteger),
    Column("token_id", BigInteger),
    Column("action", Text, nullable=False),
    Column("target", Text, nullable=False, server_default=""),
    Column("project_id", BigInteger),
    ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT", name="audit_actor_id_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="audit_project_id_fkey"),
    ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT", name="audit_token_id_fkey"),
    PrimaryKeyConstraint("id", name="audit_pkey"),
    Index("audit_action_idx", "action", "at"),
    Index("audit_actor_id_idx", "actor_id", "at"),
    Index("audit_at_idx", "at"),
)
Index(
    "audit_project_id_idx",
    audit.c.project_id,
    audit.c.at,
    postgresql_where=audit.c.project_id.is_not(None),
)


blobs = Table(
    "blobs",
    metadata,
    Column("project_id", BigInteger),
    Column("sha256", Text, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("kind", Text, nullable=False),
    Column("created_by", BigInteger),
    stamp("verified_at"),
    ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="blobs_created_by_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="blobs_project_id_fkey"),
    UniqueConstraint("project_id", "sha256", name="blobs_holder_key", postgresql_nulls_not_distinct=True),
    Index("blobs_sha256_idx", "sha256"),
)

blob_uploads = Table(
    "blob_uploads",
    metadata,
    Column("upload_id", Uuid, nullable=False),
    Column("project_id", BigInteger),
    Column("sha256", Text, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("kind", Text, nullable=False),
    Column("created_by", BigInteger, nullable=False),
    stamp("created_at"),
    ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE", name="blob_uploads_created_by_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="blob_uploads_project_id_fkey"),
    PrimaryKeyConstraint("upload_id", name="blob_uploads_pkey"),
    Index("blob_uploads_created_at_idx", "created_at"),
)

blob_deletions = Table(
    "blob_deletions",
    metadata,
    Column("sha256", Text, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("kind", Text, nullable=False),
    stamp("requested_at"),
    when("deleted_at"),
    PrimaryKeyConstraint("sha256", name="blob_deletions_pkey"),
)
Index(
    "blob_deletions_pending_idx",
    blob_deletions.c.requested_at,
    postgresql_where=blob_deletions.c.deleted_at.is_(None),
)


workers, worker_projects, worker_pairings, hub_nightly = tables_workers.worker_tables(metadata)
machine_samples = tables_workers.machine_samples_table(metadata)
machine_stops = tables_workers.machine_stops_table(metadata)
remote_outages = tables_workers.remote_outages_table(metadata)
project_networks = tables_workers.project_networks_table(metadata)
worker_pools, worker_pool_projects, worker_join_tokens = tables_pools.pool_tables(metadata, workers)

runs = Table(
    "runs",
    metadata,
    id_column(),
    Column("project_id", BigInteger, nullable=False),
    Column("plan_id", Text),
    Column("step_key", Text),
    Column("title", Text),
    Column("plan_revision", Integer),
    Column("dispatched_by", BigInteger, nullable=False),
    Column("pinned_worker_id", BigInteger),
    Column("worker_id", BigInteger),
    Column("requested_runtime", Text, nullable=False),
    Column("runtime", Text, nullable=False),
    Column("mode", Text, nullable=False),
    Column("approval", Text, nullable=False),
    Column("timeout_s", Integer, nullable=False),
    Column("attempt", SmallInteger, nullable=False, server_default="1"),
    Column("max_attempts", SmallInteger, nullable=False, server_default="3"),
    Column("parent_run_id", BigInteger),
    Column("state", Text, nullable=False, server_default="queued"),
    when("lease_expires_at"),
    Column("session_id", Text),
    Column("repo", Text),
    Column("branch", Text),
    Column("commit_sha", Text),
    Column("diffstat", JSONB),
    Column("verify", JSONB),
    Column("evidence", Text),
    Column("usage", JSONB),
    Column("error", Text),
    Column("log_sha256", Text),
    Column("diff_sha256", Text),
    Column("event_seq", Integer, nullable=False, server_default="0"),
    Column("events_acked", Integer, nullable=False, server_default="0"),
    when("cancel_requested_at"),
    Column("cancel_reason", Text),
    Column("cancelled_by", Text),
    when("takeover_requested_at"),
    when("handback_requested_at"),
    stamp("queued_at"),
    when("leased_at"),
    when("started_at"),
    when("finished_at"),
    Column("kind", Text, nullable=False, server_default="step"),
    Column("repos", JSONB),
    Column("model", Text),
    Column("model_used", Text),
    Column("effort_used", Text),
    Column("routing", JSONB),
    Column("run_seconds", Integer, nullable=False, server_default="0"),
    when("counted_at"),
    when("waiting_since"),
    when("parked_at"),
    Column("resume_of_run_id", BigInteger),
    Column("dispatched_via", Text),
    Column("schedule_id", BigInteger),
    Column("schedule_night", Date),
    Column("budget", JSONB),
    Column("request", Text),
    when("finish_requested_at"),
    Column("failure_cause", Text),
    Column("session_per_step", Boolean, nullable=False, server_default=false()),
    Column("browser", Boolean, nullable=False, server_default=false()),
    Column("browser_identities", ARRAY(BigInteger), nullable=False, server_default="{}"),
    Column("as_owner", Boolean, nullable=False, server_default=false()),
    when("as_owner_since"),
    Column("machine", Text),
    Column("cwd", Text),
    Column("claude_email", Text),
    Column("claude_profile", Text),
    when("last_activity_at"),
    Column("proofs", JSONB(none_as_null=True)),
    when("spend_at"),
    Column("spend_transcripts", Text),
    Column("priority", Text, nullable=False, server_default="medium"),
    when("last_event_at"),
    Column("follow_up", Text),
    ForeignKeyConstraint(["dispatched_by"], ["users.id"], ondelete="RESTRICT", name="runs_dispatched_by_fkey"),
    ForeignKeyConstraint(["parent_run_id"], ["runs.id"], ondelete="RESTRICT", name="runs_parent_run_id_fkey"),
    ForeignKeyConstraint(["pinned_worker_id"], ["workers.id"], ondelete="RESTRICT", name="runs_pinned_worker_id_fkey"),
    ForeignKeyConstraint(
        ["project_id", "plan_id", "plan_revision"],
        ["plan_revisions.project_id", "plan_revisions.plan_id", "plan_revisions.revision"],
        ondelete="RESTRICT",
        name="runs_project_id_plan_id_plan_revision_fkey",
    ),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="runs_project_id_fkey"),
    ForeignKeyConstraint(["resume_of_run_id"], ["runs.id"], ondelete="RESTRICT", name="runs_resume_of_run_id_fkey"),
    ForeignKeyConstraint(["schedule_id"], ["schedules.id"], ondelete="RESTRICT", name="runs_schedule_id_fkey"),
    ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="RESTRICT", name="runs_worker_id_fkey"),
    PrimaryKeyConstraint("id", name="runs_pkey"),
)
Index(
    "runs_follow_up_idx",
    runs.c.resume_of_run_id,
    postgresql_where=runs.c.follow_up.is_not(None),
)
Index(
    "runs_active_step_key",
    runs.c.project_id,
    runs.c.plan_id,
    runs.c.step_key,
    unique=True,
    postgresql_where=(runs.c.kind == "step") & runs.c.state.in_(RUN_ACTIVE),
)
Index(
    "runs_active_plan_key",
    runs.c.project_id,
    runs.c.plan_id,
    unique=True,
    postgresql_where=(runs.c.kind == "plan") & runs.c.state.in_(RUN_ACTIVE),
)
Index(
    "runs_active_review_key",
    runs.c.project_id,
    unique=True,
    postgresql_where=(runs.c.kind == "review") & runs.c.state.in_(RUN_ACTIVE),
)
Index(
    "runs_active_judge_key",
    runs.c.project_id,
    unique=True,
    postgresql_where=(runs.c.kind == "judge") & runs.c.state.in_(RUN_ACTIVE),
)
Index(
    "runs_local_session_key",
    runs.c.project_id,
    runs.c.session_id,
    unique=True,
    postgresql_where=runs.c.kind == "local",
)
Index(
    "runs_local_silent_idx",
    runs.c.last_activity_at,
    postgresql_where=(runs.c.kind == "local") & (runs.c.state != "ended"),
)
tables_pools.placement_columns(workers, runs)
Index("runs_claim_idx", runs.c.project_id, runs.c.dispatched_by, runs.c.id, postgresql_where=runs.c.state == "queued")
Index("runs_lease_idx", runs.c.lease_expires_at, postgresql_where=runs.c.state.in_(RUN_HELD))
Index("runs_worker_idx", runs.c.worker_id, runs.c.id.desc(), postgresql_where=runs.c.worker_id.is_not(None))
Index("runs_project_idx", runs.c.project_id, runs.c.id.desc())
Index("runs_step_idx", runs.c.project_id, runs.c.plan_id, runs.c.step_key, runs.c.id.desc())
Index("runs_waiting_idx", runs.c.waiting_since, postgresql_where=runs.c.state == "waiting")
Index("runs_parked_idx", runs.c.parked_at, postgresql_where=runs.c.state == "parked")
Index("runs_schedule_idx", runs.c.schedule_id, runs.c.schedule_night, postgresql_where=runs.c.schedule_id.is_not(None))

run_events = Table(
    "run_events",
    metadata,
    Column("run_id", BigInteger, nullable=False),
    Column("seq", Integer, nullable=False),
    stamp("at"),
    Column("kind", Text, nullable=False),
    Column("body", JSONB, nullable=False),
    Column("truncated", Boolean, nullable=False, server_default=false()),
    ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="run_events_run_id_fkey"),
    PrimaryKeyConstraint("run_id", "seq", name="run_events_pkey"),
)

decisions, run_inbox = tables_decisions.decision_tables(metadata)
decision_rules = tables_decisions.rule_table(metadata)
runs.append_column(Column("spawned_by_run_id", BigInteger))
runs.append_column(Column("spawned_wait_id", BigInteger))
runs.append_constraint(
    ForeignKeyConstraint(["spawned_by_run_id"], ["runs.id"], ondelete="SET NULL", name="runs_spawned_by_run_id_fkey")
)
runs.append_constraint(
    ForeignKeyConstraint(
        # decisions.run_id points at runs, so this key is made apart from the tables
        ["spawned_wait_id"],
        ["decisions.id"],
        ondelete="SET NULL",
        name="runs_spawned_wait_id_fkey",
        use_alter=True,
    )
)
Index("runs_spawned_by_idx", runs.c.spawned_by_run_id, postgresql_where=runs.c.spawned_by_run_id.is_not(None))
notifications, notification_channels, notification_deliveries = tables_decisions.notification_tables(metadata)
workflow_run_reads = tables_decisions.workflow_read_table(metadata)
secrets, secret_bindings, credential_leases = tables_credentials.credential_tables(metadata)
secret_scrubs = tables_credentials.scrub_table(metadata)
secret_transfers = tables_credentials.secret_transfer_table(metadata)
auth_apps, app_identities = tables_app_sessions.app_session_tables(metadata)
oauth_grants, oauth_secrets = tables_oauth.oauth_tables(metadata)
member_tasks, project_webhooks, webhook_deliveries = tables_workspace.member_task_tables(metadata)
dlp_policies, dlp_counts = tables_workspace.dlp_tables(metadata)
gateway_calls = tables_workspace.gateway_calls_table(metadata)

charters, schedules = tables_night.night_tables(metadata)


run_tool_stats = Table(
    "run_tool_stats",
    metadata,
    Column("run_id", BigInteger, nullable=False),
    Column("tool_name", Text, nullable=False),
    Column("calls", Integer, nullable=False),
    Column("errors", Integer, nullable=False),
    Column("duration_ms", BigInteger, nullable=False),
    Column("skills", JSONB(none_as_null=True)),
    ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="run_tool_stats_run_id_fkey"),
    PrimaryKeyConstraint("run_id", "tool_name", name="run_tool_stats_pkey"),
)


run_spend = Table(
    "run_spend",
    metadata,
    Column("run_id", BigInteger, nullable=False),
    Column("session", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("input_tokens", BigInteger, nullable=False, server_default="0"),
    Column("output_tokens", BigInteger, nullable=False, server_default="0"),
    Column("cache_read_tokens", BigInteger, nullable=False, server_default="0"),
    Column("cache_write_tokens", BigInteger, nullable=False, server_default="0"),
    Column("cache_write_1h_tokens", BigInteger, nullable=False, server_default="0"),
    Column("reasoning_tokens", BigInteger, nullable=False, server_default="0"),
    Column("reported_usd", Numeric(14, 6, asdecimal=False)),
    Column("estimated_usd", Numeric(14, 6, asdecimal=False)),
    Column("reports", Integer, nullable=False),
    Column("ends", JSONB, nullable=False),
    stamp("updated_at"),
    ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="run_spend_run_id_fkey"),
    PrimaryKeyConstraint("run_id", "session", "model", name="run_spend_pkey"),
)
Index(
    "run_spend_session_idx",
    run_spend.c.session,
    run_spend.c.run_id.desc(),
    postgresql_where=run_spend.c.session != "",
)


curator_figures = Table(
    "curator_figures",
    metadata,
    id_column(),
    Column("project_id", BigInteger, nullable=False),
    Column("schedule_id", BigInteger, nullable=False),
    Column("night", Date, nullable=False),
    Column("since", DateTime(timezone=True), nullable=False),
    Column("until", DateTime(timezone=True), nullable=False),
    Column("figures", JSONB, nullable=False),
    Column("run_id", BigInteger),
    stamp("created_at"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="curator_figures_project_id_fkey"),
    ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="RESTRICT", name="curator_figures_run_id_fkey"),
    ForeignKeyConstraint(
        ["schedule_id"], ["schedules.id"], ondelete="CASCADE", name="curator_figures_schedule_id_fkey"
    ),
    PrimaryKeyConstraint("id", name="curator_figures_pkey"),
    UniqueConstraint("project_id", "night", name="curator_figures_project_id_night_key"),
)

findings = Table(
    "findings",
    metadata,
    id_column(),
    Column("project_id", BigInteger, nullable=False),
    Column("run_id", BigInteger, nullable=False),
    Column("lens", Text, nullable=False),
    Column("severity", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("body", Text),
    Column("evidence", JSONB, nullable=False),
    Column("label", JSONB, nullable=False),
    stamp("created_at"),
    Column("fix_of", BigInteger),
    ForeignKeyConstraint(["fix_of"], ["curator_changes.id"], ondelete="SET NULL", name="findings_fix_of_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="findings_project_id_fkey"),
    ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="findings_run_id_fkey"),
    PrimaryKeyConstraint("id", name="findings_pkey"),
    Index("findings_run_idx", "run_id", "id"),
)
Index("findings_project_idx", findings.c.project_id, findings.c.id.desc())
finding_fixes, finding_fix_reads = tables_finding_fixes.finding_fix_tables(metadata)

proposals = Table(
    "proposals",
    metadata,
    id_column(),
    Column("project_id", BigInteger, nullable=False),
    Column("run_id", BigInteger, nullable=False),
    Column("lens", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("summary", Text),
    Column("paths", JSONB, nullable=False),
    Column("impacted", JSONB),
    Column("tier", SmallInteger, nullable=False),
    Column("tier_reasons", JSONB, nullable=False),
    Column("finding_ids", ARRAY(BigInteger), nullable=False, server_default="{}"),
    Column("evidence", JSONB, nullable=False),
    Column("evidence_count", Integer, nullable=False),
    Column("draft", JSONB, nullable=False),
    Column("fingerprint", Text, nullable=False),
    Column("state", Text, nullable=False, server_default="open"),
    Column("duplicate_of", BigInteger),
    Column("answered_by", BigInteger),
    when("answered_at"),
    Column("note", Text),
    when("deferred_until"),
    when("inbox_at"),
    Column("label", JSONB, nullable=False),
    stamp("created_at"),
    Column("revert_of", BigInteger),
    Column("promotion", JSONB),
    Column("fix_of", BigInteger),
    Column("system_change", JSONB),
    ForeignKeyConstraint(  # curator_changes names its proposal: a cycle, as plan_revisions_run_id_fkey
        ["fix_of"], ["curator_changes.id"], ondelete="SET NULL", name="proposals_fix_of_fkey", use_alter=True
    ),
    ForeignKeyConstraint(["answered_by"], ["users.id"], ondelete="RESTRICT", name="proposals_answered_by_fkey"),
    ForeignKeyConstraint(["duplicate_of"], ["proposals.id"], ondelete="RESTRICT", name="proposals_duplicate_of_fkey"),
    ForeignKeyConstraint(["revert_of"], ["proposals.id"], ondelete="SET NULL", name="proposals_revert_of_fkey"),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="proposals_project_id_fkey"),
    ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="proposals_run_id_fkey"),
    PrimaryKeyConstraint("id", name="proposals_pkey"),
    Index("proposals_run_idx", "run_id", "id"),
)
Index("proposals_project_idx", proposals.c.project_id, proposals.c.id.desc())
Index(
    "proposals_rejected_idx",
    proposals.c.project_id,
    proposals.c.fingerprint,
    proposals.c.answered_at.desc(),
    postgresql_where=proposals.c.state == "rejected",
)
Index("proposals_deferred_idx", proposals.c.deferred_until, postgresql_where=proposals.c.state == "deferred")
Index(
    "proposals_fix_open_key",
    proposals.c.fix_of,
    unique=True,
    postgresql_where=proposals.c.fix_of.is_not(None) & proposals.c.state.in_(("open", "deferred")),
)
Index(
    "proposals_inbox_idx",
    proposals.c.project_id,
    proposals.c.inbox_at,
    postgresql_where=proposals.c.inbox_at.is_not(None),
)

curator_briefs = tables_curator.briefs_table(metadata)

channel_link_codes = Table(
    "channel_link_codes",
    metadata,
    id_column(),
    Column("user_id", BigInteger, nullable=False),
    Column("code_hash", Text, nullable=False),
    stamp("created_at"),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    when("used_at"),
    Column("token_id", BigInteger),
    Column("kind", Text, nullable=False),
    ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="CASCADE", name="channel_link_codes_token_id_fkey"),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="channel_link_codes_user_id_fkey"),
    PrimaryKeyConstraint("id", name="channel_link_codes_pkey"),
    UniqueConstraint("code_hash", name="channel_link_codes_code_hash_key"),
    Index("channel_link_codes_user_idx", "user_id"),
)

accounts, account_policies, run_accounts, user_emails, provider_accounts = tables_accounts.account_tables(metadata)
agent_profiles, agent_profile_versions = tables_profiles.profile_tables(metadata, runs, credential_leases)
agent_systems, agent_system_revisions = tables_systems.system_tables(metadata)
account_pools, account_pool_members = tables_account_pools.account_pool_tables(metadata)
guard_terms, guard_targets = tables_guard.guard_tables(metadata)
chats, chat_members, chat_messages, chat_mentions, chat_reactions, chat_events = chat_tables(metadata, runs)
chat_bridges, chat_bridge_codes, chat_bridge_messages = bridge_tables(metadata)
chat_label_shares = share_table(metadata)
system_traces, system_spans, agent_ask_briefs = tables_traces.trace_tables(metadata)
orchestrator_threads = tables_orchestrator.orchestrator_tables(metadata)
plugins, plugin_versions, project_plugins, plugin_configs, run_plugins = tables_plugins.plugin_tables(metadata, runs)
plugin_tokens, plugin_backends, plugin_deliveries, project_agent_types = tables_plugins.backend_tables(metadata, runs)
retired_project_plugins = tables_plugins.retired_table(metadata)
plugin_cron = tables_plugins.cron_table(metadata)
market_sources, plugin_publishers, market_install_requests = tables_market.market_tables(metadata)
hub_identity, market_listings, market_bundles, market_orders, market_payouts, market_purchases = (
    tables_seller.seller_tables(metadata)
)
hub_settings, builder_proposals, autonomy_policies = tables_settings.settings_tables(metadata)
triage_chats, run_triage = tables_triage.triage_tables(metadata, projects, runs)
proposal_threads = tables_triage.proposal_thread_table(metadata)
run_outputs, run_output_links = tables_outputs.output_tables(metadata, projects)
notification_mutes = tables_outputs.mute_table(metadata)
push_devices, notification_preferences = tables_push.push_tables(metadata)
today_marks = tables_push.today_table(metadata)
plan_run_choices = tables_push.plan_run_choice_table(metadata)
project_notification_defaults = tables_push.project_defaults_table(metadata)
attachments, run_inbox_attachments = tables_attachments.attachment_tables(metadata)
srs, tasks, canvas, agent_questions = tables_plugins.core_plugin_tables(metadata)
docs = tables_docs.docs_tables(metadata)
signal_keys, signals, signal_ingest_keys, hub_events = tables_signals.signal_tables(metadata)
goals, goal_revisions = tables_goals.goal_tables(metadata)
problems, problem_revisions = tables_problems.problem_tables(metadata)
problem_evidence = tables_problems.evidence_table(metadata)
rules, rule_revisions, rule_recurrences = tables_rules.rule_tables(metadata)
rule_loads = tables_rules.loads_table(metadata)
intakes = tables_intake.intake_table(metadata)
opportunities, opportunity_revisions, opportunity_answers = tables_opportunities.opportunity_tables(metadata)
opportunity_evidence = tables_opportunities.evidence_table(metadata)
loop_states, loop_items, loop_item_events = tables_loop.loop_tables(metadata)
srs_delivery = tables_delivery.delivery_table(metadata)
srs_baselines = tables_delivery.baseline_table(metadata)
context_answer_loads = tables_context.loads_table(metadata)
session_digests, session_transcripts, transcript_parts, session_facets = tables_sessions.session_tables(metadata)
history_runs, facet_clusters = tables_sessions.history_tables(metadata, runs, RUN_ACTIVE)
history_lines, history_indexed = tables_sessions.search_tables(metadata)
curator_changes, curator_repo_checks, curator_ledger, replay_tasks, curator_replays = tables_curator.tables(
    metadata, runs, RUN_ACTIVE
)
curator_playbook, curator_playbook_deltas = tables_curator.playbook_tables(metadata)
curator_probes = tables_curator.probe_tables(metadata)
curator_change_repos = tables_curator.change_repos_table(metadata)
curator_evolve_runs, curator_evolve_candidates, curator_evolve_arm_cache = tables_curator.evolve_tables(metadata)
Index(
    "runs_active_evolve_key",
    runs.c.project_id,
    unique=True,
    postgresql_where=(runs.c.kind == "evolve") & runs.c.state.in_(RUN_ACTIVE),
)
curator_probe_runs = tables_curator.probe_run_tables(metadata, runs, RUN_ACTIVE)
merge_queue, merge_events, merge_samples, merge_breakers = tables_merge.merge_tables(metadata)
merge_checks = tables_merge.check_table(metadata)
plugin_notice_keys = tables_plugin_notices.plugin_notice_tables(metadata)
project_plugin_pins = tables_plugin_pins.plugin_pin_tables(metadata)
plugin_records, plugin_record_leases = tables_plugin_records.plugin_record_tables(metadata)
org_units, org_seats, autonomy_ceilings, autonomy_prefs, autonomy_stops, worker_shares = tables_org.org_tables(
    metadata, runs, secrets
)
credential_shares, credential_share_projects = tables_accounts.share_tables(metadata, credential_leases)
invites = tables_invites.invite_tables(metadata)
browser_identities = tables_browser.browser_tables(metadata)
kg_ingests, kg_configs, kg_pending_runs, kg_builds, kg_source_files, kg_health = tables_kg.kg_tables(metadata)
kg_review_dismissals = tables_kg.review_dismissals(metadata)
kg_decisions, kg_decision_events = tables_kg.decision_tables(metadata)
kg_query_labels = tables_kg.query_labels(metadata)
kg_eval_sets = tables_kg.eval_sets(metadata)
kg_semantic = tables_kg.semantic_settings(metadata)
kg_vector_cache = tables_kg.vector_cache(metadata)
kg_named_graphs = tables_kg.named_graphs(metadata)
kg_settings, kg_settings_changes = tables_kg.kg_settings_tables(metadata)
kg_optimize_runs = tables_kg.optimize_runs(metadata)
kg_init_runs = tables_kg.init_runs(metadata)
kg_uploads = tables_kg.uploads(metadata)
kg_answer_jobs, kg_answers = tables_kg.answer_tables(metadata)
kg_entity_map_runs = tables_kg.entity_map_runs(metadata)
_kg_graph = tables_kg.graph_tables(metadata)
kg_corpus_items, kg_memo_entries = _kg_graph["kg_corpus_items"], _kg_graph["kg_memo_entries"]
kg_nodes, kg_edges, kg_text_rows = _kg_graph["kg_nodes"], _kg_graph["kg_edges"], _kg_graph["kg_text_rows"]
kg_embeddings, kg_graph_heads = _kg_graph["kg_embeddings"], _kg_graph["kg_graph_heads"]
kg_provenance, kg_asked = _kg_graph["kg_provenance"], _kg_graph["kg_asked"]
kg_review_rows = _kg_graph["kg_review_rows"]
kg_branches, kg_branch_ops = _kg_graph["kg_branches"], _kg_graph["kg_branch_ops"]
release_schedules, release_cycles, release_runs, release_tags, release_checks = tables_release.release_tables(
    metadata, runs, RUN_ACTIVE
)
ops_cursors, ops_batches, ops_items = tables_ops.ops_tables(metadata)
cron_jobs, cron_fires, cron_offers = tables_cron.cron_tables(metadata)
cron_hooks, cron_hook_deliveries = tables_cron.cron_hook_tables(metadata)
tables_cron.cron_columns(runs)
