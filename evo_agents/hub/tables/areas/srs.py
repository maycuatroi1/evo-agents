"""Tables of the core plugin srs: documents, versions, items, reviews, findings and use-case releases."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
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
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey

DOCUMENT_KINDS = ("srs", "spec")
ITEM_KINDS = (
    "section",
    "use_case",
    "business_rule",
    "screen",
    "nfr",
    "cbr",
    "glossary",
    "approval_page",
    "revision_history",
)
VERSION_STATES = ("draft", "in_review", "approved", "superseded", "withdrawn")
REF_RELS = ("uses_screen", "refines", "relates")
REVIEW_ROLES = ("ba", "qa", "dev")
REVIEW_DECISIONS = ("approve", "request_changes")
RELEASE_CHANGES = ("added", "changed", "removed")
PENDING_SPLIT = "another release of the same review is still to be handled: the last one splits"
SLUG = r"^[a-z0-9][a-z0-9-]{0,99}$"
MAX_TITLE_CHARS = 300
MAX_ITEM_TITLE_CHARS = 500
MAX_SUMMARY_CHARS = 500
MAX_CODE_CHARS = 100
MAX_REVIEW_CHARS = 10_000
MAX_COMMENT_CHARS = 20_000
MAX_FIELD_CHARS = 100
MAX_QUOTE_CHARS = 2_000
MAX_CONTEXT_CHARS = 200
FINDING_KINDS = ("duplicate", "contradiction", "kg_conflict", "overlap")
FINDING_LEVELS = ("info", "advisory", "decide")
FINDING_STATUSES = ("open", "resolved", "waived")
SOURCE_KINDS = ("node", "code", "path", "version")
MAX_SOURCES = 20
MAX_SOURCE_CHARS = 300
MAX_FINDING_SUMMARY_CHARS = 2_000
MAX_RESOLUTION_CHARS = 10_000
MAX_CHAT_LINK_CHARS = 500
LATEST_COMMITS = 3
MAX_COMMIT_AUTHORS = MAX_SOURCES * LATEST_COMMITS
ACCEPTANCE_OUTCOMES = ("passed", "failed", "waived", "cleared")
EVIDENCE_KINDS = ("url", "file", "output")
MAX_EVIDENCE = 20
MAX_EVIDENCE_REF_CHARS = 2_000
MAX_ENVIRONMENT_CHARS = 200
FRAME_TASK_PREFIX = "srs:"


KG_NODE_KINDS = {"use_case": "UseCase", "business_rule": "Requirement", "nfr": "Requirement", "cbr": "Requirement"}


def kg_node_id(kind: str, code: str | None) -> str | None:
    node = KG_NODE_KINDS.get(kind)
    return f"{node.lower()}:{' '.join(code.split())}" if node and code and code.strip() else None


def frame_task_key(slug: str, version: int, code: str) -> str:
    return f"{FRAME_TASK_PREFIX}{slug}:{version}:{' '.join(code.split())}"


def code_key(code: str) -> str:
    return " ".join(code.split()).casefold()


@dataclass(frozen=True)
class SrsTables:
    documents: Table
    texts: Table
    versions: Table
    items: Table
    codes: Table
    item_versions: Table
    refs: Table
    reviews: Table
    comments: Table
    findings: Table
    settle_chats: Table
    approval_tasks: Table
    use_case_reviews: Table
    use_case_revisions: Table
    use_case_releases: Table
    acceptance_results: Table


def _documents(metadata: MetaData) -> Table:
    name = "srs_documents"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("slug", Text, nullable=False),
        Column("title", Text, nullable=False),
        Column("kind", Text, nullable=False, server_default="srs"),
        Column("template", Text, nullable=False, server_default="srs-basic"),
        Column("approved_version", Integer),
        Column("label", JSONB, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("archived_at", DateTime(timezone=True)),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="srs_documents_pkey"),
        UniqueConstraint("project_id", "slug", name="srs_documents_slug_key"),
    )


def _texts(metadata: MetaData) -> Table:
    return Table(
        "srs_texts",
        metadata,
        Column("sha256", Text, nullable=False),
        Column("body", Text, nullable=False),
        PrimaryKeyConstraint("sha256", name="srs_texts_pkey"),
    )


def _versions(metadata: MetaData) -> Table:
    name = "srs_versions"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("parent_number", Integer),
        Column("state", Text, nullable=False, server_default="draft"),
        Column("round", Integer, nullable=False, server_default="0"),
        Column("author_id", BigInteger, nullable=False),
        Column("drafted_by_run", BigInteger),
        Column("summary", Text, nullable=False, server_default=""),
        Column("preamble_sha256", Text),
        Column("content_sha256", Text, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("submitted_at", DateTime(timezone=True)),
        Column("decided_at", DateTime(timezone=True)),
        Column("review_run_id", BigInteger),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "author_id", "users", ondelete="RESTRICT"),
        fkey(name, "drafted_by_run", "runs", ondelete="SET NULL"),
        fkey(name, "preamble_sha256", "srs_texts", ondelete="RESTRICT", field="sha256"),
        fkey(name, "review_run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_versions_pkey"),
        UniqueConstraint("document_id", "number", name="srs_versions_number_key"),
        Index("srs_versions_review_run_idx", "review_run_id"),
    )


def _items(metadata: MetaData) -> Table:
    name = "srs_items"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("key", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("code", Text),
        Column("created_in", Integer, nullable=False),
        Column("retired_in", Integer),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="srs_items_pkey"),
        UniqueConstraint("document_id", "key", name="srs_items_key_key"),
    )


def _codes(metadata: MetaData) -> Table:
    name = "srs_codes"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("code_key", Text, nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("code", Text, nullable=False),
        Column("is_primary", Boolean, nullable=False, server_default=false()),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        PrimaryKeyConstraint("project_id", "code_key", name="srs_codes_pkey"),
        Index("srs_codes_item_idx", "item_id"),
    )


def _item_versions(metadata: MetaData) -> Table:
    name = "srs_item_versions"
    return Table(
        name,
        metadata,
        Column("version_id", BigInteger, nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("parent_item_id", BigInteger),
        Column("position", Integer, nullable=False),
        Column("heading_level", Integer),
        Column("title", Text, nullable=False),
        Column("fields", JSONB, nullable=False, server_default="{}"),
        Column("body_sha256", Text, nullable=False),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "parent_item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "body_sha256", "srs_texts", ondelete="RESTRICT", field="sha256"),
        PrimaryKeyConstraint("version_id", "item_id", name="srs_item_versions_pkey"),
        UniqueConstraint("version_id", "position", name="srs_item_versions_position_key"),
        Index("srs_item_versions_item_idx", "item_id"),
    )


def _refs(metadata: MetaData) -> Table:
    name = "srs_refs"
    return Table(
        name,
        metadata,
        Column("version_id", BigInteger, nullable=False),
        Column("from_item", BigInteger, nullable=False),
        Column("rel", Text, nullable=False),
        Column("to_item", BigInteger, nullable=False),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "from_item", "srs_items", ondelete="CASCADE"),
        fkey(name, "to_item", "srs_items", ondelete="CASCADE"),
        PrimaryKeyConstraint("version_id", "from_item", "rel", "to_item", name="srs_refs_pkey"),
    )


def _reviews(metadata: MetaData) -> Table:
    name = "srs_reviews"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("round", Integer, nullable=False),
        Column("reviewer_id", BigInteger, nullable=False),
        Column("role", Text),
        Column("decision", Text, nullable=False),
        Column("body", Text, nullable=False, server_default=""),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "reviewer_id", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="srs_reviews_pkey"),
        UniqueConstraint("version_id", "round", "reviewer_id", name="srs_reviews_reviewer_key"),
    )


def _comments(metadata: MetaData) -> Table:
    name = "srs_comments"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("version_id", BigInteger),
        Column("item_id", BigInteger),
        Column("parent_id", BigInteger),
        Column("author_id", BigInteger, nullable=False),
        Column("run_id", BigInteger),
        Column("body", Text, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("resolved_by", BigInteger),
        Column("resolved_at", DateTime(timezone=True)),
        Column("field", Text),
        Column("quote", Text),
        Column("prefix", Text),
        Column("suffix", Text),
        Column("start_offset", Integer),
        Column("ask_run_id", BigInteger),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "parent_id", "srs_comments", ondelete="CASCADE"),
        fkey(name, "author_id", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "resolved_by", "users", ondelete="RESTRICT"),
        fkey(name, "ask_run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_comments_pkey"),
        Index("srs_comments_document_idx", "document_id", "id"),
    )


def _findings(metadata: MetaData) -> Table:
    name = "srs_findings"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("item_id", BigInteger),
        Column("kind", Text, nullable=False),
        Column("level", Text, nullable=False),
        Column("sources", JSONB, nullable=False),
        Column("summary", Text, nullable=False),
        Column("status", Text, nullable=False, server_default="open"),
        Column("resolution", Text),
        Column("resolution_sources", JSONB, nullable=False, server_default="[]"),
        Column("settled_by", BigInteger),
        Column("settled_at", DateTime(timezone=True)),
        Column("chat_link", Text),
        Column("run_id", BigInteger),
        Column("label", JSONB, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("commit_authors", JSONB, nullable=False, server_default="[]"),
        Column("options", JSONB, nullable=False, server_default="[]"),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "settled_by", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_findings_pkey"),
        Index("srs_findings_document_idx", "document_id", "id"),
    )


def _settle_chats(metadata: MetaData) -> Table:
    name = "srs_settle_chats"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("chat_id", BigInteger, nullable=False),
        Column("root_message_id", BigInteger, nullable=False),
        Column("review_run_id", BigInteger),
        Column("agent_run_id", BigInteger),
        Column("opened_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "chat_id", "chats", ondelete="CASCADE"),
        fkey(name, "root_message_id", "chat_messages", ondelete="CASCADE"),
        fkey(name, "review_run_id", "runs", ondelete="SET NULL"),
        fkey(name, "agent_run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_settle_chats_pkey"),
        UniqueConstraint("version_id", name="srs_settle_chats_version_id_key"),
        UniqueConstraint("chat_id", name="srs_settle_chats_chat_id_key"),
    )


def _approval_tasks(metadata: MetaData) -> Table:
    name = "srs_approval_tasks"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("previous_version", Integer),
        Column("approved_by", BigInteger, nullable=False),
        Column("split_run_id", BigInteger),
        Column("outcome", JSONB, nullable=False, server_default="{}"),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "approved_by", "users", ondelete="RESTRICT"),
        fkey(name, "split_run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_approval_tasks_pkey"),
        UniqueConstraint("version_id", name="srs_approval_tasks_version_id_key"),
        UniqueConstraint("split_run_id", name="srs_approval_tasks_split_run_id_key"),
    )


def _use_case_reviews(metadata: MetaData) -> Table:
    name = "srs_use_case_reviews"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("reviewer_id", BigInteger, nullable=False),
        Column("role", Text),
        Column("decision", Text, nullable=False),
        Column("body", Text, nullable=False, server_default=""),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "reviewer_id", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="srs_use_case_reviews_pkey"),
        Index("srs_use_case_reviews_version_idx", "version_id", "item_id"),
    )


def _use_case_revisions(metadata: MetaData) -> Table:
    name = "srs_use_case_revisions"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("rev", Integer, nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("fingerprint", Text),
        Column("author_id", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("submitted_at", DateTime(timezone=True)),
        Column("submitted_by", BigInteger),
        Column("round", Integer, nullable=False, server_default="0"),
        Column("review_run_id", BigInteger),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "author_id", "users", ondelete="RESTRICT"),
        fkey(name, "submitted_by", "users", ondelete="RESTRICT"),
        fkey(name, "review_run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_use_case_revisions_pkey"),
        UniqueConstraint("item_id", "rev", name="srs_use_case_revisions_rev_key"),
        Index("srs_use_case_revisions_document_idx", "document_id", "item_id", "rev"),
        Index("srs_use_case_revisions_review_run_idx", "review_run_id"),
    )


def _use_case_releases(metadata: MetaData) -> Table:
    name = "srs_use_case_releases"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("rev", Integer, nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("change", Text, nullable=False),
        Column("released_by", BigInteger),
        Column("released_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("tasks", JSONB),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "released_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="srs_use_case_releases_pkey"),
        UniqueConstraint("item_id", "rev", name="srs_use_case_releases_rev_key"),
        Index("srs_use_case_releases_document_idx", "document_id", "item_id", "id"),
    )


def _acceptance_results(metadata: MetaData) -> Table:
    name = "srs_acceptance_results"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("version_id", BigInteger, nullable=False),
        Column("criterion", Text, nullable=False),
        Column("digest", Text, nullable=False),
        Column("words", Text, nullable=False),
        Column("outcome", Text, nullable=False),
        Column("evidence", JSONB, nullable=False, server_default="[]"),
        Column("environment", Text),
        Column("note", Text, nullable=False, server_default=""),
        Column("recorded_by", BigInteger, nullable=False),
        Column("run_id", BigInteger),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "item_id", "srs_items", ondelete="CASCADE"),
        fkey(name, "version_id", "srs_versions", ondelete="CASCADE"),
        fkey(name, "recorded_by", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="srs_acceptance_results_pkey"),
        Index("srs_acceptance_results_item_idx", "item_id", "digest", "id"),
        Index("srs_acceptance_results_document_idx", "document_id", "id"),
        Index("srs_acceptance_results_run_idx", "run_id"),
    )


def srs_tables(metadata: MetaData) -> SrsTables:
    return SrsTables(
        documents=_documents(metadata),
        texts=_texts(metadata),
        versions=_versions(metadata),
        items=_items(metadata),
        codes=_codes(metadata),
        item_versions=_item_versions(metadata),
        refs=_refs(metadata),
        reviews=_reviews(metadata),
        comments=_comments(metadata),
        findings=_findings(metadata),
        settle_chats=_settle_chats(metadata),
        approval_tasks=_approval_tasks(metadata),
        use_case_reviews=_use_case_reviews(metadata),
        use_case_revisions=_use_case_revisions(metadata),
        use_case_releases=_use_case_releases(metadata),
        acceptance_results=_acceptance_results(metadata),
    )
