"""Tables of the core plugin canvas (Lean Canvas claims, revisions, evidence, proposals, judgings, baselines)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import fkey

CELLS = (
    "problem",
    "customer_segments",
    "unique_value_proposition",
    "solution",
    "channels",
    "revenue_streams",
    "cost_structure",
    "key_metrics",
    "unfair_advantage",
)
STATUSES = ("assumption", "testing", "validated", "invalidated", "retired")
CONFIDENCES = ("low", "medium", "high")
DELIVERIES = ("code", "action")
DEFAULT_DELIVERY = "code"
CHANGES = (
    "create",
    "edit",
    "archive",
    "unarchive",
    "undo",
    "import",
    "proposal",
    "baseline",
)
ACTORS = ("person", "agent", "hub")
EVIDENCE_KINDS = ("signal", "feedback", "interview", "experiment", "market", "doc", "simulation")
DIRECTIONS = ("supports", "contradicts", "neutral")
SLUG = r"^[a-z0-9][a-z0-9-]{0,99}$"
MAX_NAME_CHARS = 200
MAX_DESCRIPTION_CHARS = 10_000
MAX_TEXT_CHARS = 2_000
MAX_REASON_CHARS = 1_000
MAX_SUMMARY_CHARS = 4_000
MAX_URL_CHARS = 2_000
PROPOSAL_KINDS = ("create", "change")
PROPOSAL_STATUSES = ("open", "accepted", "rejected", "stale")
VERDICTS = ("supports", "contradicts", "irrelevant")
JUDGED_SOURCES = ("signal", "evidence")
JUDGED_EVIDENCE_KINDS = ("interview", "experiment", "market")
MAX_JUDGED_TEXT_CHARS = 4_096
BASELINE_KINDS = ("weekly", "push")
BASELINE_STATUSES = ("proposed", "approved", "expired")
ITEM_KINDS = ("status", "value_check", "overdue", "new")
DECISIONS = (
    "accepted",
    "rejected",
    "deferred",
    "extended",
    "retired",
    "included",
)
WEEK = r"^[0-9]{4}-W[0-9]{2}$"
MAX_TIME_ZONE_CHARS = 64


@dataclass(frozen=True)
class CanvasTables:
    canvases: Table
    claims: Table
    revs: Table
    evidence: Table
    proposals: Table
    judgings: Table
    baselines: Table
    baseline_items: Table


def _canvases(metadata: MetaData) -> Table:
    name = "canvas_canvases"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("slug", Text, nullable=False),
        Column("name", Text, nullable=False),
        Column("description", Text, nullable=False, server_default=""),
        Column("label", JSONB, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("archived_at", DateTime(timezone=True)),
        Column("archived_by", BigInteger),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        fkey(name, "archived_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="canvas_canvases_pkey"),
        UniqueConstraint("project_id", "slug", name="canvas_canvases_slug_key"),
    )


def _claims(metadata: MetaData) -> Table:
    name = "canvas_claims"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("canvas_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("cell", Text, nullable=False),
        Column("position", Integer, nullable=False, server_default="0"),
        Column("text", Text, nullable=False),
        Column("status", Text, nullable=False, server_default="assumption"),
        Column("confidence", Text, nullable=False, server_default="medium"),
        Column("test_card", JSONB),
        Column("rev", Integer, nullable=False, server_default="1"),
        Column("label", JSONB, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("archived_at", DateTime(timezone=True)),
        Column("use_cases", ARRAY(Text), nullable=False, server_default="{}"),
        Column("signal_keys", ARRAY(Text), nullable=False, server_default="{}"),
        Column("problems", ARRAY(Text), nullable=False, server_default="{}"),
        Column("opportunities", ARRAY(Text), nullable=False, server_default="{}"),
        Column("delivery", Text, nullable=False, server_default="code"),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "canvas_id", "canvas_canvases", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="canvas_claims_pkey"),
        UniqueConstraint("project_id", "number", name="canvas_claims_number_key"),
        Index("canvas_claims_canvas_idx", "canvas_id", "cell", "position"),
    )


def _revs(metadata: MetaData) -> Table:
    name = "canvas_claim_revs"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("claim_id", BigInteger, nullable=False),
        Column("rev", Integer, nullable=False),
        Column("content", JSONB, nullable=False),
        Column("change", Text, nullable=False),
        Column("undo_of", Integer),
        Column("actor", Text, nullable=False),
        Column("user_id", BigInteger),
        Column("run_id", BigInteger),
        Column("runtime", Text),
        Column("model", Text),
        Column("chat_message_id", BigInteger),
        Column("reason", Text, nullable=False, server_default=""),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("baseline_id", BigInteger),
        fkey(name, "claim_id", "canvas_claims", ondelete="CASCADE"),
        fkey(name, "user_id", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "chat_message_id", "chat_messages", ondelete="SET NULL"),
        fkey(name, "baseline_id", "canvas_baselines", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="canvas_claim_revs_pkey"),
        UniqueConstraint("claim_id", "rev", name="canvas_claim_revs_rev_key"),
    )


def _evidence(metadata: MetaData) -> Table:
    name = "canvas_evidence"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("claim_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("direction", Text, nullable=False),
        Column("summary", Text, nullable=False),
        Column("url", Text),
        Column("observed_on", Date),
        Column("synthetic", Boolean, nullable=False, server_default=false()),
        Column("label", JSONB, nullable=False),
        Column("actor", Text, nullable=False),
        Column("user_id", BigInteger),
        Column("run_id", BigInteger),
        Column("runtime", Text),
        Column("model", Text),
        Column("chat_message_id", BigInteger),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("confirmed_by", BigInteger),
        Column("confirmed_at", DateTime(timezone=True)),
        Column("withdrawn_at", DateTime(timezone=True)),
        Column("withdrawn_by", BigInteger),
        Column("withdrawn_reason", Text),
        Column("basis", JSONB),
        Column("rests_on_run", Boolean, nullable=False, server_default=false()),
        fkey(name, "claim_id", "canvas_claims", ondelete="CASCADE"),
        fkey(name, "user_id", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "chat_message_id", "chat_messages", ondelete="SET NULL"),
        fkey(name, "confirmed_by", "users", ondelete="RESTRICT"),
        fkey(name, "withdrawn_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="canvas_evidence_pkey"),
        Index("canvas_evidence_claim_idx", "claim_id", "id"),
    )


def _proposals(metadata: MetaData) -> Table:
    name = "canvas_proposals"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("canvas_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("claim_id", BigInteger),
        Column("base_rev", Integer),
        Column("fields", JSONB, nullable=False),
        Column("reason", Text, nullable=False),
        Column("synthetic", Boolean, nullable=False, server_default=false()),
        Column("label", JSONB, nullable=False),
        Column("actor", Text, nullable=False),
        Column("user_id", BigInteger),
        Column("run_id", BigInteger),
        Column("runtime", Text),
        Column("model", Text),
        Column("chat_message_id", BigInteger),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("status", Text, nullable=False, server_default="open"),
        Column("rev", Integer),
        Column("decided_by", BigInteger),
        Column("decided_at", DateTime(timezone=True)),
        Column("decided_reason", Text),
        Column("evidence_id", BigInteger),
        fkey(name, "canvas_id", "canvas_canvases", ondelete="CASCADE"),
        fkey(name, "claim_id", "canvas_claims", ondelete="CASCADE"),
        fkey(name, "user_id", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "chat_message_id", "chat_messages", ondelete="SET NULL"),
        fkey(name, "decided_by", "users", ondelete="RESTRICT"),
        fkey(name, "evidence_id", "canvas_evidence", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="canvas_proposals_pkey"),
        Index("canvas_proposals_canvas_idx", "canvas_id", "status", "id"),
        Index("canvas_proposals_claim_idx", "claim_id", "status"),
    )


def _judgings(metadata: MetaData) -> Table:
    name = "canvas_judgings"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("canvas_id", BigInteger, nullable=False),
        Column("claim_id", BigInteger, nullable=False),
        Column("run_id", BigInteger),
        Column("source", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("key_id", BigInteger),
        Column("signal_id", BigInteger),
        Column("evidence_id", BigInteger),
        Column("text", Text, nullable=False),
        Column("synthetic", Boolean, nullable=False, server_default=false()),
        Column("rests_on_run", Boolean, nullable=False, server_default=false()),
        Column("label", JSONB, nullable=False),
        Column("measured_at", DateTime(timezone=True), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("verdict", Text),
        Column("reason", Text),
        Column("judged_at", DateTime(timezone=True)),
        Column("verdict_evidence_id", BigInteger),
        fkey(name, "canvas_id", "canvas_canvases", ondelete="CASCADE"),
        fkey(name, "claim_id", "canvas_claims", ondelete="CASCADE"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "key_id", "signal_keys", ondelete="RESTRICT"),
        fkey(name, "signal_id", "signals", ondelete="SET NULL"),
        fkey(name, "evidence_id", "canvas_evidence", ondelete="SET NULL"),
        fkey(name, "verdict_evidence_id", "canvas_evidence", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="canvas_judgings_pkey"),
        Index("canvas_judgings_claim_idx", "claim_id", "measured_at"),
        Index("canvas_judgings_run_idx", "run_id"),
    )


def _baselines(metadata: MetaData) -> Table:
    name = "canvas_baselines"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("canvas_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("kind", Text, nullable=False),
        Column("week", Text),
        Column("due_at", DateTime(timezone=True)),
        Column("time_zone", Text),
        Column("status", Text, nullable=False, server_default="proposed"),
        Column("label", JSONB, nullable=False),
        Column("created_by", BigInteger),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("approved_at", DateTime(timezone=True)),
        Column("expired_at", DateTime(timezone=True)),
        Column("snapshot", JSONB),
        fkey(name, "canvas_id", "canvas_canvases", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="canvas_baselines_pkey"),
        UniqueConstraint("canvas_id", "number", name="canvas_baselines_number_key"),
        UniqueConstraint("canvas_id", "week", name="canvas_baselines_week_key"),
        Index("canvas_baselines_status_idx", "canvas_id", "status"),
    )


def _baseline_items(metadata: MetaData) -> Table:
    name = "canvas_baseline_items"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("baseline_id", BigInteger, nullable=False),
        Column("claim_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("from_status", Text, nullable=False),
        Column("at_status", Text, nullable=False),
        Column("to_status", Text),
        Column("claim_rev", Integer, nullable=False),
        Column("proposal_id", BigInteger),
        Column("deadline", Date),
        Column("evidence_ids", ARRAY(BigInteger), nullable=False, server_default="{}"),
        Column("proposers", ARRAY(BigInteger), nullable=False, server_default="{}"),
        Column("label", JSONB, nullable=False),
        Column("decision", Text),
        Column("decided_by", BigInteger),
        Column("decided_at", DateTime(timezone=True)),
        Column("new_deadline", Date),
        Column("reason", Text),
        Column("rev", Integer),
        fkey(name, "baseline_id", "canvas_baselines", ondelete="CASCADE"),
        fkey(name, "claim_id", "canvas_claims", ondelete="CASCADE"),
        fkey(name, "proposal_id", "canvas_proposals", ondelete="SET NULL"),
        fkey(name, "decided_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="canvas_baseline_items_pkey"),
        UniqueConstraint("baseline_id", "claim_id", name="canvas_baseline_items_claim_key"),
        Index("canvas_baseline_items_claim_idx", "claim_id"),
    )


def canvas_tables(metadata: MetaData) -> CanvasTables:
    return CanvasTables(
        canvases=_canvases(metadata),
        claims=_claims(metadata),
        revs=_revs(metadata),
        evidence=_evidence(metadata),
        proposals=_proposals(metadata),
        judgings=_judgings(metadata),
        baselines=_baselines(metadata),
        baseline_items=_baseline_items(metadata),
    )
