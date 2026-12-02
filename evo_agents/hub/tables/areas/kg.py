"""The tables of a project's knowledge graph on the hub, which ``evo_agents.hub.tables.core`` adds to its metadata and exposes
as its own attributes (``tables.kg_ingests``, ``tables.kg_configs``, ``tables.kg_pending_runs``, ``tables.kg_builds``,
``tables.kg_source_files``, ``tables.kg_health``, ``tables.kg_review_dismissals``, ``tables.kg_decisions``,
``tables.kg_decision_events``): queries name them there.

kg_ingests (0001) holds the connector runs machines pushed, with what each log says of its source (0252, 0253),
kg_configs (0006) the knowledge config the build reads, kg_pending_runs (0006) the runs waiting for their blobs, and
kg_builds (0006, 0008) each build with its artifact
(``evo_agents.hub.server.kg``, ``evo_agents.hub.kg.build.build``). kg_builds.coverage, kg_source_files and kg_health (0055)
say how healthy the graph is over time: what each build covers, the files each git source holds in the latest
build, and each measure of the graph against the default branches on the forge (``evo_agents.hub.server.kg.routes.health``).
kg_review_dismissals (0141) holds the items of the review queue writers dismissed (``evo_agents.kg.review``); 0199 lets
a dismissal name the seventh rule, conflicting_claim, and 0249 the five rules of the ontology.
kg_decisions and kg_decision_events (0142) hold the decisions writers took on the graph and the proposals agents made,
with each step of their history (``evo_agents.hub.kg.sources.decisions``). kg_query_labels (0178) holds each kg_search of a
session or a run with what the agent opened after it, under the label of the session or the run
(``evo_agents.hub.kg.store.labels``), as ``tables.kg_query_labels``. kg_eval_sets (0179) holds each version of a project's
retrieval question set (``evo_agents.hub.server.kg.routes.eval_sets``), as ``tables.kg_eval_sets``. kg_optimize_runs (0182)
holds each run of the KG optimize loop (``evo_agents.hub.server.kg.routes.optimize``), as ``tables.kg_optimize_runs``.
kg_uploads (0200) holds each archive a writer sends as a source with ``hub kg upload``
(``evo_agents.hub.server.kg.routes.uploads``), as ``tables.kg_uploads``. kg_answer_jobs and kg_answers (0207) hold each
file of questions sent with ``hub kg answer`` and each of its questions with the agent's answer
(``evo_agents.hub.server.kg.routes.answers``), as ``tables.kg_answer_jobs`` and ``tables.kg_answers``.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Double,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    column,
    false,
    or_,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import stamp, when


def _ingest_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    """(kg_ingests, kg_configs, kg_pending_runs), added to ``metadata``."""
    ingests = Table(
        "kg_ingests",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("run_id", Uuid, nullable=False),
        Column("source", Text, nullable=False),
        Column("log_sha256", Text, nullable=False),
        Column("log_size", BigInteger, nullable=False),
        Column("pushed_by", BigInteger, nullable=False),
        stamp("received_at"),
        *_run_facts(),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="kg_ingests_project_id_fkey"),
        ForeignKeyConstraint(["pushed_by"], ["users.id"], ondelete="RESTRICT", name="kg_ingests_pushed_by_fkey"),
        PrimaryKeyConstraint("project_id", "run_id", name="kg_ingests_pkey"),
    )
    Index("kg_ingests_source_idx", ingests.c.project_id, ingests.c.source)
    configs = Table(
        "kg_configs",
        metadata,
        Column("project_id", BigInteger, nullable=False, autoincrement=False),
        Column("digest", Text, nullable=False),
        Column("knowledge", JSONB, nullable=False),
        Column("ontology", JSONB),
        Column("updated_by", BigInteger, nullable=False),
        stamp("updated_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="kg_configs_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT", name="kg_configs_updated_by_fkey"),
        PrimaryKeyConstraint("project_id", name="kg_configs_pkey"),
    )
    pending = Table(
        "kg_pending_runs",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("run_id", Uuid, nullable=False),
        Column("source", Text, nullable=False),
        Column("log_sha256", Text, nullable=False),
        Column("log_size", BigInteger, nullable=False),
        Column("blobs", ARRAY(Text), nullable=False),
        Column("pushed_by", BigInteger, nullable=False),
        stamp("created_at"),
        *_run_facts(),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_pending_runs_project_id_fkey"
        ),
        ForeignKeyConstraint(["pushed_by"], ["users.id"], ondelete="CASCADE", name="kg_pending_runs_pushed_by_fkey"),
        PrimaryKeyConstraint("project_id", "run_id", name="kg_pending_runs_pkey"),
    )
    return ingests, configs, pending


def _run_facts() -> tuple[Column, ...]:
    """What a run's log says of its source (``evo_agents.hub.kg.protocol.RunFacts``, 0252): read when the run is pushed,
    or by the next build for a run pushed before 0252, whose ``status`` is null until then."""
    return (
        Column("status", Text),
        Column("lineage", Text),
        Column("epoch", Text),
        Column("run_started_at", Text),
        Column("run_finished_at", Text),
        Column("cursor", JSONB(none_as_null=True)),  # a Python None is SQL NULL, not JSON null
        Column("held", JSONB(none_as_null=True)),  # 0253: the removals the run's deletion guard held back
        Column("listed", JSONB(none_as_null=True)),  # 0253: the scopes the run listed completely
    )


def _builds(metadata: MetaData) -> Table:
    builds = Table(
        "kg_builds",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("job_id", BigInteger),
        Column("status", Text, nullable=False),
        Column("requested_by", BigInteger),
        Column("config_digest", Text),
        Column("runs", Integer),
        Column("artifact_sha256", Text),
        Column("artifact_size", BigInteger),
        Column("content_hash", Text),
        Column("nodes", Integer),
        Column("edges", Integer),
        Column("error", Text),
        stamp("queued_at"),
        when("started_at"),
        when("finished_at"),
        Column("artifact_reused_from", BigInteger),
        when("artifact_pruned_at"),
        Column("coverage", JSONB),
        ForeignKeyConstraint(
            ["artifact_reused_from"], ["kg_builds.id"], ondelete="RESTRICT", name="kg_builds_artifact_reused_from_fkey"
        ),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="kg_builds_project_id_fkey"),
        ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT", name="kg_builds_requested_by_fkey"),
        PrimaryKeyConstraint("id", name="kg_builds_pkey"),
        UniqueConstraint("job_id", name="kg_builds_job_id_key"),
    )
    Index("kg_builds_project_idx", builds.c.project_id, builds.c.id.desc())
    Index(
        "kg_builds_succeeded_idx",
        builds.c.project_id,
        builds.c.id.desc(),
        postgresql_where=builds.c.status == "succeeded",
    )
    Index(
        "kg_builds_artifact_idx",
        builds.c.project_id,
        builds.c.id.desc(),
        postgresql_where=builds.c.artifact_sha256.is_not(None),
    )
    Index(
        "kg_builds_artifact_sha256_idx",
        builds.c.artifact_sha256,
        postgresql_where=builds.c.artifact_sha256.is_not(None),
    )
    return builds


def _health_tables(metadata: MetaData) -> tuple[Table, Table]:
    """(kg_source_files, kg_health), added to ``metadata`` (0055)."""
    files = Table(
        "kg_source_files",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("source", Text, nullable=False),
        Column("build_id", BigInteger, nullable=False),
        Column("read_commit", Text),
        Column("files", JSONB, nullable=False),
        Column("file_count", Integer, nullable=False),
        Column("truncated", Boolean, nullable=False, server_default=false()),
        stamp("updated_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_source_files_project_id_fkey"
        ),
        ForeignKeyConstraint(["build_id"], ["kg_builds.id"], ondelete="CASCADE", name="kg_source_files_build_id_fkey"),
        PrimaryKeyConstraint("project_id", "source", name="kg_source_files_pkey"),
    )
    health = Table(
        "kg_health",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        stamp("measured_at"),
        Column("build_id", BigInteger),
        Column("body", JSONB, nullable=False),
        Column("error", Text),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_health_project_id_fkey"),
        ForeignKeyConstraint(["build_id"], ["kg_builds.id"], ondelete="SET NULL", name="kg_health_build_id_fkey"),
        PrimaryKeyConstraint("id", name="kg_health_pkey"),
        Index("kg_health_project_idx", "project_id", "measured_at"),
    )
    return files, health


def review_dismissals(metadata: MetaData) -> Table:
    """kg_review_dismissals (0141), added to ``metadata``: the items of a project's review queue a writer dismissed,
    by fingerprint (``evo_agents.hub.server.kg.routes.review``)."""
    return Table(
        "kg_review_dismissals",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("fingerprint", Text, nullable=False),
        Column("rule", Text, nullable=False),
        Column("reason", Text, nullable=False),
        Column("dismissed_by", BigInteger),  # a member; NULL when a core plugin dismissed it (0174)
        stamp("dismissed_at"),
        Column("build_id", BigInteger),
        Column("dismissed_by_plugin", Text),  # the id of the core plugin that dismissed it, else NULL (0174)
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_review_dismissals_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["dismissed_by"], ["users.id"], ondelete="RESTRICT", name="kg_review_dismissals_dismissed_by_fkey"
        ),
        ForeignKeyConstraint(
            ["build_id"], ["kg_builds.id"], ondelete="SET NULL", name="kg_review_dismissals_build_id_fkey"
        ),
        PrimaryKeyConstraint("project_id", "fingerprint", name="kg_review_dismissals_pkey"),
    )


def decision_tables(metadata: MetaData) -> tuple[Table, Table]:
    """(kg_decisions, kg_decision_events) (0142), added to ``metadata``: each decision of a project's graph, by its
    number in the project, and each step of its history, by the project's revision it made
    (``evo_agents.hub.kg.sources.decisions``)."""
    decisions = Table(
        "kg_decisions",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("kind", Text, nullable=False),
        Column("state", Text, nullable=False),
        Column("src", Text, nullable=False),
        Column("rel", Text),
        Column("dst", Text),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_decisions_project_id_fkey"),
        PrimaryKeyConstraint("id", name="kg_decisions_pkey"),
        UniqueConstraint("project_id", "number", name="kg_decisions_project_id_number_key"),
    )
    events = Table(
        "kg_decision_events",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("rev", Integer, nullable=False),
        Column("decision_id", BigInteger, nullable=False),
        Column("action", Text, nullable=False),
        Column("actor_id", BigInteger),  # a member; NULL when a core plugin took the step (0174)
        stamp("at"),
        Column("reason", Text, nullable=False),
        Column("build_id", BigInteger),
        Column("actor_plugin", Text),  # the id of the core plugin that took it, else NULL (0174)
        Column("origin", Text),  # the loop that took it, as kg-optimize, else NULL (0180)
        Column("run_id", BigInteger),  # that loop's run, when it named one (0180)
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_decision_events_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["decision_id"], ["kg_decisions.id"], ondelete="CASCADE", name="kg_decision_events_decision_id_fkey"
        ),
        ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT", name="kg_decision_events_actor_id_fkey"),
        ForeignKeyConstraint(
            ["build_id"], ["kg_builds.id"], ondelete="SET NULL", name="kg_decision_events_build_id_fkey"
        ),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="kg_decision_events_run_id_fkey"),
        PrimaryKeyConstraint("project_id", "rev", name="kg_decision_events_pkey"),
        Index("kg_decision_events_decision_idx", "decision_id"),
    )
    return decisions, events


def query_labels(metadata: MetaData) -> Table:
    """kg_query_labels (0178), added to ``metadata``: each kg_search of a session or a run as its facet read it, with
    the label of the session or the run (``evo_agents.hub.kg.store.labels``)."""
    name = "kg_query_labels"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("session_id", Text),
        Column("run_id", BigInteger),
        Column("seq", Integer, nullable=False),
        Column("at", Text),  # where the result came: FILE:LINE of a transcript, the seq of a run's event
        when("searched_at"),
        Column("query", Text, nullable=False),
        Column("results", JSONB, nullable=False),
        Column("clicks", JSONB, nullable=False),
        Column("grep_after", Boolean, nullable=False),
        Column("after_grep", JSONB, nullable=False),
        Column("label", JSONB, nullable=False),
        stamp("created_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name=f"{name}_run_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        CheckConstraint(column("kind").in_(("session", "run")), name=f"{name}_kind_check"),
        CheckConstraint(
            or_(
                and_(column("kind") == "session", column("session_id").is_not(None), column("run_id").is_(None)),
                and_(column("kind") == "run", column("run_id").is_not(None)),
            ),
            name=f"{name}_owner_check",
        ),
        Index(f"{name}_session_idx", "project_id", "session_id"),
        Index(f"{name}_run_idx", "run_id"),
        Index(f"{name}_project_idx", "project_id", "searched_at"),
    )


def eval_sets(metadata: MetaData) -> Table:
    """kg_eval_sets (0179), added to ``metadata``: each version of a project's question set for ``kg eval``, its
    name, its questions as JSON objects (``evo_agents.kg.eval.core``), the digest of what they ask and answer, and who
    put it."""
    name = "kg_eval_sets"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("version", Integer, nullable=False),
        Column("name", Text, nullable=False),
        Column("questions", JSONB, nullable=False),
        Column("digest", Text, nullable=False),
        Column("created_by", BigInteger),
        stamp("created_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_created_by_fkey"),
        PrimaryKeyConstraint("project_id", "version", name=f"{name}_pkey"),
        CheckConstraint("version >= 1", name=f"{name}_version_check"),
    )


SEMANTIC_MODES = ("off", "index", "on")  # whether a project's graph is searched by meaning too


def semantic_settings(metadata: MetaData) -> Table:
    """kg_semantic (0181), added to ``metadata``: whether a project's graph is searched by meaning too
    (``evo_agents.kg.rank.semantic``): ``off``; ``index``, its builds write the vectors but kg_search ranks by words; ``on``,
    kg_search fuses both. A project without a row is off. The model the vectors come from, who set it last, when."""
    name = "kg_semantic"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("mode", Text, nullable=False),
        Column("model", Text, nullable=False),
        Column("updated_by", BigInteger),
        stamp("updated_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        PrimaryKeyConstraint("project_id", name=f"{name}_pkey"),
        CheckConstraint(column("mode").in_(SEMANTIC_MODES), name=f"{name}_mode_check"),
        CheckConstraint("char_length(model) BETWEEN 1 AND 200", name=f"{name}_model_check"),
    )


def vector_cache(metadata: MetaData) -> Table:
    """kg_vector_cache (0254), added to ``metadata``: the vectors a project's builds embedded, by model and digest of
    the text (``evo_agents.hub.kg.store.semantic.HubCache``), so a build embeds only the rows whose text changed. A build
    forgets the vectors no row of its graph has."""
    name = "kg_vector_cache"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("model", Text, nullable=False),
        Column("digest", Text, nullable=False),
        Column("vector", LargeBinary, nullable=False),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        PrimaryKeyConstraint("project_id", "model", "digest", name=f"{name}_pkey"),
    )


GRAPH_NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,62}$"  # of a named graph; ``default`` is the implicit one


def named_graphs(metadata: MetaData) -> Table:
    """kg_named_graphs (0216), added to ``metadata``: the named graphs of a project (``docs/kg.md``, Named graphs): a
    name, what it is for, and the sources of the project it holds (``sources``, ids of repos, uploads and connectors).
    The kg tools read one by narrowing the project's one build to those sources at query time
    (``evo_agents.kg.graph.scope``); nothing else of the graph is kept per named graph. ``default``, every source, has
    no row. Who made it, who changed it last, when."""
    name = "kg_named_graphs"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("description", Text, nullable=False, server_default=""),
        Column("sources", JSONB, nullable=False, server_default="[]"),
        Column("created_by", BigInteger),
        Column("updated_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_created_by_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "name", name=f"{name}_project_id_name_key"),
        CheckConstraint(
            and_(column("name").regexp_match(GRAPH_NAME_PATTERN), column("name") != "default"),
            name=f"{name}_name_check",
        ),
        CheckConstraint("char_length(description) <= 500", name=f"{name}_description_check"),
        CheckConstraint("jsonb_typeof(sources) = 'array'", name=f"{name}_sources_check"),
    )


def kg_settings_tables(metadata: MetaData) -> tuple[Table, Table]:
    """(kg_settings, kg_settings_changes) (0196), added to ``metadata``: the KG settings of a project that differ from
    the defaults (``evo_agents.kg.settings``; its semantic mode and model stay in kg_semantic), and every change to
    them: who made it (a member or the run of an agent), when, why, the figures it cites, the values before and after,
    and for an undo the change it undid."""
    name = "kg_settings"
    settings = Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("overrides", JSONB, nullable=False),
        Column("updated_by", BigInteger),
        Column("updated_run_id", BigInteger),
        stamp("updated_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        ForeignKeyConstraint(["updated_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_updated_run_id_fkey"),
        PrimaryKeyConstraint("project_id", name=f"{name}_pkey"),
    )
    changes_name = "kg_settings_changes"
    changes = Table(
        changes_name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("changed_by", BigInteger),
        Column("run_id", BigInteger),
        Column("reason", Text),
        Column("figures", JSONB),
        Column("before", JSONB, nullable=False),
        Column("after", JSONB, nullable=False),
        Column("undoes", BigInteger),
        stamp("changed_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{changes_name}_project_id_fkey"
        ),
        ForeignKeyConstraint(["changed_by"], ["users.id"], ondelete="SET NULL", name=f"{changes_name}_changed_by_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name=f"{changes_name}_run_id_fkey"),
        ForeignKeyConstraint(
            ["undoes"], [f"{changes_name}.id"], ondelete="SET NULL", name=f"{changes_name}_undoes_fkey"
        ),
        PrimaryKeyConstraint("id", name=f"{changes_name}_pkey"),
        CheckConstraint(column("kind").in_(SETTINGS_KINDS), name=f"{changes_name}_kind_check"),
        Index(f"{changes_name}_project_idx", "project_id", "id"),
    )
    return settings, changes


SETTINGS_KINDS = ("set", "undo")
OPTIMIZE_ACTIVE = ("measuring", "running", "after")  # the states of a KG optimize run in flight
OPTIMIZE_STATES = (*OPTIMIZE_ACTIVE, "done", "reverted", "failed")
INIT_ACTIVE = ("queued", "running")  # the states of a kg_init run in flight
INIT_STATES = (*INIT_ACTIVE, "done", "failed")
INIT_VIAS = ("first_build", "profile", "manual")  # what asked for a kg_init run


def optimize_runs(metadata: MetaData) -> Table:
    """kg_optimize_runs (0182), added to ``metadata``: each run of the KG optimize loop of a project
    (``evo_agents.hub.server.kg.routes.optimize``), by night or asked for, its state, the review run of the agent it queued,
    the builds measured before and after, the weight of the asked column it left in effect, what it measured and
    decided (``body``), and its report. One run a project is in flight at a time, one a night."""
    name = "kg_optimize_runs"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("via", Text, nullable=False),
        Column("requested_by", BigInteger),
        Column("night", Date),
        Column("state", Text, nullable=False),
        Column("agent_run_id", BigInteger),
        Column("before_build_id", BigInteger),
        Column("after_build_id", BigInteger),
        Column("asked_weight", Double),
        Column("body", JSONB, nullable=False),
        Column("report", Text),
        Column("notification_id", BigInteger),
        Column("error", Text),
        stamp("created_at"),
        stamp("updated_at"),
        when("ended_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_requested_by_fkey"),
        ForeignKeyConstraint(["agent_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_agent_run_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        CheckConstraint(column("via").in_(("night", "manual")), name=f"{name}_via_check"),
        CheckConstraint(column("state").in_(OPTIMIZE_STATES), name=f"{name}_state_check"),
        Index(f"{name}_project_idx", "project_id", "id"),
        Index(f"{name}_agent_run_idx", "agent_run_id"),
    )
    Index(f"{name}_active_key", table.c.project_id, unique=True, postgresql_where=table.c.state.in_(OPTIMIZE_ACTIVE))
    Index(f"{name}_night_key", table.c.project_id, table.c.night, unique=True, postgresql_where=table.c.via == "night")
    return table


def init_runs(metadata: MetaData) -> Table:
    """kg_init_runs (0197), added to ``metadata``: each kg_init run of a project (``evo_agents.hub.server.kg.routes.init``): the
    Curator configures the graph from its data profile. What asked for it (``via``: its first build, a profile that
    changed a lot, a call), the reasons, the build and the profile it was given, the review run of the agent it queued
    (lens kg_init), what it was shown and decided (``body``), its report; the review run that wrote its starter
    questions first (lens kg_questions, 0201). One run a project is in flight at a time."""
    name = "kg_init_runs"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("via", Text, nullable=False),
        Column("requested_by", BigInteger),
        Column("state", Text, nullable=False),
        Column("why", JSONB, nullable=False),
        Column("build_id", BigInteger),
        Column("profile", JSONB),
        Column("agent_run_id", BigInteger),
        Column("body", JSONB, nullable=False),
        Column("report", Text),
        Column("error", Text),
        stamp("created_at"),
        stamp("updated_at"),
        when("ended_at"),
        Column("questions_run_id", BigInteger),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_requested_by_fkey"),
        ForeignKeyConstraint(["agent_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_agent_run_id_fkey"),
        ForeignKeyConstraint(
            ["questions_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_questions_run_id_fkey"
        ),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        CheckConstraint(column("via").in_(INIT_VIAS), name=f"{name}_via_check"),
        CheckConstraint(column("state").in_(INIT_STATES), name=f"{name}_state_check"),
        Index(f"{name}_project_idx", "project_id", "id"),
        Index(f"{name}_agent_run_idx", "agent_run_id"),
        Index(f"{name}_questions_run_idx", "questions_run_id"),
    )
    Index(f"{name}_active_key", table.c.project_id, unique=True, postgresql_where=table.c.state.in_(INIT_ACTIVE))
    return table


ENTITY_MAP_ACTIVE = ("queued", "running")  # the states of an entity map run in flight
ENTITY_MAP_STATES = (*ENTITY_MAP_ACTIVE, "done", "failed")
ENTITY_MAP_VIAS = ("first_build", "stale", "manual")  # what asked for an entity map run


def entity_map_runs(metadata: MetaData) -> Table:
    """kg_entity_map_runs (0212), added to ``metadata``: each run that maps a project's entities to its code
    (``evo_agents.hub.server.kg.routes.entity_map_run``, lens kg_entity_map). What asked for it (``via``: the first build under
    strategy entity-graph-agent, citations gone stale, a call), the reasons, the build it read, the review run of the
    agent it queued, the maps that run posted, the revision of each item the run's sink read when it was queued
    (``revs``, what the next run's ``changed`` compares with), and what it was shown (``body``). One run a project is
    in flight at a time."""
    name = "kg_entity_map_runs"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("via", Text, nullable=False),
        Column("requested_by", BigInteger),
        Column("state", Text, nullable=False),
        Column("why", JSONB, nullable=False),
        Column("build_id", BigInteger),
        Column("agent_run_id", BigInteger),
        Column("maps", Integer, nullable=False, server_default="0"),
        Column("revs", JSONB),
        Column("body", JSONB, nullable=False),
        Column("error", Text),
        stamp("created_at"),
        stamp("updated_at"),
        when("ended_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_requested_by_fkey"),
        ForeignKeyConstraint(["agent_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_agent_run_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        CheckConstraint(column("via").in_(ENTITY_MAP_VIAS), name=f"{name}_via_check"),
        CheckConstraint(column("state").in_(ENTITY_MAP_STATES), name=f"{name}_state_check"),
        Index(f"{name}_project_idx", "project_id", "id"),
        Index(f"{name}_agent_run_idx", "agent_run_id"),
    )
    Index(f"{name}_active_key", table.c.project_id, unique=True, postgresql_where=table.c.state.in_(ENTITY_MAP_ACTIVE))
    return table


UPLOAD_STATES = ("uploading", "extracting", "extracted", "failed")  # of an archive sent with `hub kg upload`


def uploads(metadata: MetaData) -> Table:
    """kg_uploads (0200), added to ``metadata``: each archive a writer sends as a source of a project's graph
    (``evo_agents.hub.server.kg.routes.uploads``), by S3 multipart upload to ``object_key``. Its source, label (by names),
    sender, name, size, SHA-256 and part size, the store's multipart id while parts come, its state, what reading it
    found (``report``), the build that follows, and when the hub told how the flow after it ended (``told_at``, 0206,
    ``evo_agents.hub.server.kg.routes.pipeline``). One upload of the same archive by the same sender to the same source is in
    flight at a time, so a second call resumes the first."""
    name = "kg_uploads"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("source", Text, nullable=False),
        Column("label", JSONB, nullable=False),
        Column("name", Text, nullable=False),
        Column("size", BigInteger, nullable=False),
        Column("sha256", Text, nullable=False),
        Column("part_size", BigInteger, nullable=False),
        Column("object_key", Text, nullable=False),
        Column("multipart_id", Text),
        Column("state", Text, nullable=False),
        Column("report", JSONB, nullable=False, server_default="{}"),
        Column("build_id", BigInteger),
        Column("error", Text),
        Column("created_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        when("uploaded_at"),
        when("ended_at"),
        when("told_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["build_id"], ["kg_builds.id"], ondelete="SET NULL", name=f"{name}_build_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_created_by_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("object_key", name=f"{name}_object_key_key"),
        CheckConstraint(column("state").in_(UPLOAD_STATES), name=f"{name}_state_check"),
        Index(f"{name}_project_idx", "project_id", "id"),
    )
    Index(
        f"{name}_resume_key",
        table.c.project_id,
        table.c.created_by,
        table.c.sha256,
        table.c.source,
        unique=True,
        postgresql_where=table.c.state == "uploading",
    )
    return table


ANSWER_STATES = ("running", "done", "failed")  # of an answer job of `hub kg answer`


def answer_tables(metadata: MetaData) -> tuple[Table, Table]:
    """(kg_answer_jobs, kg_answers) (0207), added to ``metadata``: each file of questions a writer sends with ``hub kg
    answer`` (``evo_agents.hub.server.kg.routes.answers``), with the digest a second send finds it by, its batch size, the run
    asking its current batch and its state; and each question of a job at its position, with its id, the run that asked
    it and the agent's answer and evidence, or the error it ended with."""
    jobs_name, name = "kg_answer_jobs", "kg_answers"
    jobs = Table(
        jobs_name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("created_by", BigInteger),
        Column("digest", Text, nullable=False),
        Column("questions", Integer, nullable=False),
        Column("batch_size", Integer, nullable=False),
        Column("state", Text, nullable=False),
        Column("run_id", BigInteger),
        Column("runs", Integer, nullable=False, server_default="0"),
        when("waiting_since"),
        Column("note", Text),
        Column("error", Text),
        stamp("created_at"),
        stamp("updated_at"),
        when("ended_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{jobs_name}_project_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name=f"{jobs_name}_created_by_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name=f"{jobs_name}_run_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{jobs_name}_pkey"),
        CheckConstraint(column("state").in_(ANSWER_STATES), name=f"{jobs_name}_state_check"),
        Index(f"{jobs_name}_project_idx", "project_id", "id"),
    )
    answers = Table(
        name,
        metadata,
        Column("job_id", BigInteger, nullable=False),
        Column("position", Integer, nullable=False),
        Column("qid", Text, nullable=False),
        Column("question", Text, nullable=False),
        Column("run_id", BigInteger),
        Column("answer", Text),
        Column("evidence", JSONB, nullable=False, server_default="[]"),
        Column("error", Text),
        when("asked_at"),
        when("replied_at"),
        ForeignKeyConstraint(["job_id"], [f"{jobs_name}.id"], ondelete="CASCADE", name=f"{name}_job_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name=f"{name}_run_id_fkey"),
        PrimaryKeyConstraint("job_id", "position", name=f"{name}_pkey"),
        UniqueConstraint("job_id", "qid", name=f"{name}_job_id_qid_key"),
        Index(f"{name}_run_idx", "run_id"),
    )
    return jobs, answers


def kg_tables(metadata: MetaData) -> tuple[Table, Table, Table, Table, Table, Table]:
    """(kg_ingests, kg_configs, kg_pending_runs, kg_builds, kg_source_files, kg_health), added to ``metadata``."""
    ingests, configs, pending = _ingest_tables(metadata)
    builds = _builds(metadata)
    return (ingests, configs, pending, builds, *_health_tables(metadata))


def _scoped(name: str, metadata: MetaData, key: str, *columns: Column) -> Table:
    """A table of a project's graph rows on one branch (0, main, or a ``kg_branches`` id), keyed by ``key``."""
    table = Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("branch_id", BigInteger, nullable=False, server_default="0"),
        Column(key, Text, nullable=False),
        *columns,
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        PrimaryKeyConstraint("project_id", "branch_id", key, name=f"{name}_pkey"),
    )
    return table


def _label_columns() -> tuple[Column, ...]:
    return (
        Column("label_lvl", Integer),
        Column("label_loc", Integer),
        Column("label_int", Text),
        Column("label_aud", Text),
    )


def graph_tables(metadata: MetaData) -> dict[str, Table]:
    """The graph a build writes to Postgres (0248, plan kg-centralized-on-hub, ``evo_agents.hub.kg.store.rows``): the
    corpus items with their row hash, the memo of what was extracted from a row hash, the nodes, edges, text rows,
    provenance, asked rows, review rows (clusters and review items) and embeddings of each branch, the head of each branch (``kg_graph_heads``), and the branches with their
    operations. A node or edge row holds the columns of ``graph_model.NODE_COLUMNS`` and ``EDGE_COLUMNS``, props as JSON
    text, so a snapshot read from it hashes as one of the graph the build assembled (``evo_agents.kg.content``)."""
    corpus = _scoped(
        "kg_corpus_items",
        metadata,
        "item_key",
        Column("source_id", Text, nullable=False),
        Column("row_hash", Text, nullable=False),
        Column("content_sha256", Text, nullable=False),
        Column("label", JSONB, nullable=False),
        Column("audience", ARRAY(Text), nullable=False, server_default="{}"),
        Column("body", JSONB, nullable=False),
        stamp("updated_at"),
    )
    memo = Table(
        "kg_memo_entries",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("extractor", Text, nullable=False),
        Column("row_hash", Text, nullable=False),
        Column("result", JSONB, nullable=False),
        stamp("created_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_memo_entries_project_id_fkey"
        ),
        PrimaryKeyConstraint("project_id", "extractor", "row_hash", name="kg_memo_entries_pkey"),
    )
    nodes = _scoped(
        "kg_nodes",
        metadata,
        "node_id",
        Column("kind", Text, nullable=False),
        Column("name", Text),
        Column("props", Text, nullable=False),
        Column("status", Text),
        Column("conf", Double),
        *_label_columns(),
        Column("aliases", Text, nullable=False, server_default="[]"),
        Column("label_guards", JSONB(none_as_null=True)),  # 0267: the atoms of a PolicyDNF, else NULL
    )
    edges = _scoped(
        "kg_edges",
        metadata,
        "edge_id",
        Column("src", Text, nullable=False),
        Column("rel", Text, nullable=False),
        Column("dst", Text, nullable=False),
        Column("props", Text, nullable=False),
        Column("status", Text),
        Column("conf", Double),
        *_label_columns(),
        Column("label_guards", JSONB(none_as_null=True)),  # 0267: as kg_nodes.label_guards
    )
    Index("kg_edges_src_idx", edges.c.project_id, edges.c.branch_id, edges.c.src)
    Index("kg_edges_dst_idx", edges.c.project_id, edges.c.branch_id, edges.c.dst)
    text_rows = _scoped(
        "kg_text_rows",
        metadata,
        "row_key",
        Column("node_id", Text, nullable=False),
        Column("row", JSONB, nullable=False),
    )
    provenance = _scoped(
        "kg_provenance",
        metadata,
        "row_key",
        Column("elem_id", Text, nullable=False),
        Column("row", JSONB, nullable=False),
    )
    Index("kg_provenance_elem_idx", provenance.c.project_id, provenance.c.branch_id, provenance.c.elem_id)  # 0271
    asked = _scoped(
        "kg_asked",
        metadata,
        "row_key",
        Column("node_id", Text, nullable=False),
        Column("row", JSONB, nullable=False),
    )
    review_rows = _scoped(
        "kg_review_rows",
        metadata,
        "row_key",
        Column("elem_id", Text, nullable=False),
        Column("row", JSONB, nullable=False),
    )
    embeddings = _scoped(
        "kg_embeddings",
        metadata,
        "row_key",
        Column("node_id", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("aud", Text),
        Column("vector", LargeBinary, nullable=False),
    )
    heads = Table(
        "kg_graph_heads",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("branch_id", BigInteger, nullable=False, server_default="0"),
        Column("build_id", BigInteger),
        Column("content_hash", Text, nullable=False),
        Column("top_label", ARRAY(Integer), nullable=False),
        Column("top_audience", ARRAY(Text), nullable=False, server_default="{}"),
        Column("summary", JSONB, nullable=False, server_default="{}"),
        Column("vectors", JSONB),
        Column("asked_weight", Double),
        stamp("updated_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_graph_heads_project_id_fkey"
        ),
        ForeignKeyConstraint(["build_id"], ["kg_builds.id"], ondelete="SET NULL", name="kg_graph_heads_build_id_fkey"),
        PrimaryKeyConstraint("project_id", "branch_id", name="kg_graph_heads_pkey"),
    )
    branches = Table(
        "kg_branches",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("base_build_id", BigInteger),
        Column("status", Text, nullable=False, server_default="open"),
        Column("created_by", BigInteger),
        stamp("created_at"),
        CheckConstraint(column("status").in_(("open", "merged", "closed")), name="kg_branches_status_check"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_branches_project_id_fkey"),
        ForeignKeyConstraint(
            ["base_build_id"], ["kg_builds.id"], ondelete="SET NULL", name="kg_branches_base_build_id_fkey"
        ),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name="kg_branches_created_by_fkey"),
        PrimaryKeyConstraint("id", name="kg_branches_pkey"),
        UniqueConstraint("project_id", "name", name="kg_branches_project_id_name_key"),
    )
    ops = Table(
        "kg_branch_ops",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("branch_id", BigInteger, nullable=False),
        Column("op", Text, nullable=False),
        Column("payload", JSONB, nullable=False),
        Column("by_user", BigInteger),
        stamp("at"),
        ForeignKeyConstraint(
            ["branch_id"], ["kg_branches.id"], ondelete="CASCADE", name="kg_branch_ops_branch_id_fkey"
        ),
        ForeignKeyConstraint(["by_user"], ["users.id"], ondelete="SET NULL", name="kg_branch_ops_by_user_fkey"),
        PrimaryKeyConstraint("id", name="kg_branch_ops_pkey"),
    )
    Index("kg_branch_ops_branch_idx", ops.c.branch_id, ops.c.id)
    found = (corpus, memo, nodes, edges, text_rows, provenance, asked, review_rows, embeddings, heads, branches, ops)
    return {t.name: t for t in found}
