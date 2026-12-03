"""The tables of the core plugin srs (0046, 0064, 0069, 0070, 0071, 0098, 0285), which ``evo_agents.hub.tables.core`` adds to its
metadata as ``tables.srs``: queries name them there (``tables.srs.documents``). The plugin's code is ``evo_agents.hub.server.srs``; the hub owns
the tables because its one chain of migrations creates them (``docs/plugins.md``, Core plugins).

- srs_documents: a BA document of a project, an SRS of a template or a free specification (``kind``), with its slug,
  title, the version approved last, and the label every row of the document carries (the project's by default).
- srs_versions: each save of a document, never changed after: its number (1 and up within the document), the number
  it was built on, its state (draft, in_review, approved, superseded, withdrawn), the review round, its author, the run
  that drafted it when an agent did, its summary, the text before the first heading and the SHA-256 of its content,
  and the task run of @ba's review of its current round, when one was handed (0069).
- srs_texts: the Markdown bodies, kept once by SHA-256, so a version that leaves an item as it was adds no text.
- srs_items: an item's identity across versions: its key (the hub's, fixed), its kind, its code (null for a plain
  section), the version it appeared in and the one it was dropped in.
- srs_codes: every code and alias an item ever held, by the code's normalized form, unique in the project, so no two
  items share one and a dropped item's codes are never given again.
- srs_item_versions: an item as one version has it: parent, position, heading level, title, fields and body.
- srs_refs: links between the items of a version (uses_screen, refines, relates).
- srs_reviews: an approval or a request for changes of a version in a review round, with the role it counts for.
- srs_comments: threads of comments on a document, a version or an item; a thread on an item may be anchored to a
  passage of it (0227: the part, the passage, the text around it, its offset) and keep the run of @ba it asked to
  answer.
- srs_findings (0069): each conflict @ba found in a document, with the version it was found on, the item it is about
  (null for the whole document), its kind and level, the sources that show it (at least one), a summary, its status
  (open, resolved, waived) and how it was settled: the resolution, who settled it (null when settled from the graph),
  when, the sources that settled it and the link of the chat message; the run that wrote it, and the document's label.
  ``commit_authors`` (0070) holds the author emails of the newest commits of the files its sources name, as the run
  that recorded it read the knowledge graph: whom its settle chat invites. No route returns them.
- srs_settle_chats (0070): the settle chat of a version whose review by @ba ended with findings of level decide still
  open: one chat a version and one version a chat, its first message, the review run whose end opened it and the chat
  run its first message started.
- srs_approval_tasks (0071): what the hub did to the project's tasks when a version was approved while the project
  enabled the plugin tasks: one row a version, the version approved before it that it was compared with, the member
  whose approval made it approved, the task run of @ba that splits the frame tasks (whom ``tasks__create`` of that
  run acts for) and what was done (``outcome``). A second call for the same version finds the row and does nothing.
- srs_use_case_reviews (0098): an approval or a request for changes a writer gave one use case of a version in review,
  with the version it was given on, the item, the role it counts for and a note; a later review of the same reviewer on
  the same use case replaces the earlier one when they are counted, and the earlier one stays.
- srs_use_case_revisions (0226): each revision of a use case, r1 and up: one more each time a saved version changes how
  the use case reads (``use_case_reviews.fingerprints``), with the version it first appears in, its author, the
  SHA-256 of that reading (null for the revision of the version that dropped it), and, once a writer sent it to review
  on its own, when, by whom, its round and @ba's review of that round.
- srs_use_case_releases (0226): each approved revision of a use case, the version its approval was given on, what it
  did since the release before (added, changed, removed) and who approved it; the newest release of each use case is
  the document's approved baseline, apart from its chain of versions. ``tasks`` holds what the plugin did to the
  project's tasks once it handled the release.
- srs_acceptance_results (0285): each result of an acceptance criterion of a use case (``models.acceptance``, ac1 and
  up from its expectation): the version and the criterion's id it was recorded on, the digest and the words of the
  criterion then, the outcome (passed or failed with at least one piece of evidence, waived with a reason, or cleared),
  the evidence (a URL, a file of the hub's blob store or an output of a run), the environment it ran on, a note, the
  member who recorded it and the run whose agent did. A criterion's result is the newest row of its use case with its
  digest; the rest are history.
"""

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

DOCUMENT_KINDS = ("srs", "spec")  # srs_documents.kind
ITEM_KINDS = (  # srs_items.kind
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
VERSION_STATES = ("draft", "in_review", "approved", "superseded", "withdrawn")  # srs_versions.state
REF_RELS = ("uses_screen", "refines", "relates")  # srs_refs.rel
REVIEW_ROLES = ("ba", "qa", "dev")  # srs_reviews.role
REVIEW_DECISIONS = ("approve", "request_changes")  # srs_reviews.decision
RELEASE_CHANGES = ("added", "changed", "removed")  # srs_use_case_releases.change
# srs_use_case_releases.tasks.no_split of a release that made a frame task while the rest of its review is still to be
# handled: the last release of the review hands the one split run (hub.server.srs.service.auto_tasks), the Loop waits for it
PENDING_SPLIT = "another release of the same review is still to be handled: the last one splits"
SLUG = r"^[a-z0-9][a-z0-9-]{0,99}$"  # srs_documents.slug
MAX_TITLE_CHARS = 300  # of a document
MAX_ITEM_TITLE_CHARS = 500
MAX_SUMMARY_CHARS = 500  # of a version
MAX_CODE_CHARS = 100
MAX_REVIEW_CHARS = 10_000
MAX_COMMENT_CHARS = 20_000
MAX_FIELD_CHARS = 100  # srs_comments.field
MAX_QUOTE_CHARS = 2_000  # srs_comments.quote: the passage a thread is anchored to
MAX_CONTEXT_CHARS = 200  # srs_comments.prefix and suffix
FINDING_KINDS = ("duplicate", "contradiction", "kg_conflict", "overlap")  # srs_findings.kind
FINDING_LEVELS = ("info", "advisory", "decide")  # srs_findings.level; an open decide finding holds approval
FINDING_STATUSES = ("open", "resolved", "waived")  # srs_findings.status
SOURCE_KINDS = ("node", "code", "path", "version")  # of a source; a version only settles a finding
MAX_SOURCES = 20  # of a finding, and of what settled it
MAX_SOURCE_CHARS = 300  # of a source's ref
MAX_FINDING_SUMMARY_CHARS = 2_000
MAX_RESOLUTION_CHARS = 10_000
MAX_CHAT_LINK_CHARS = 500
LATEST_COMMITS = (
    3  # the newest commits of a source's file whose authors a finding keeps (evo_agents.hub.kg.serve.graph)
)
MAX_COMMIT_AUTHORS = MAX_SOURCES * LATEST_COMMITS  # of srs_findings.commit_authors
ACCEPTANCE_OUTCOMES = ("passed", "failed", "waived", "cleared")  # srs_acceptance_results.outcome
EVIDENCE_KINDS = ("url", "file", "output")  # of a piece of evidence: a URL, an attachment, an output of a run
MAX_EVIDENCE = 20  # pieces of evidence of one result
MAX_EVIDENCE_REF_CHARS = 2_000
MAX_ENVIRONMENT_CHARS = 200
FRAME_TASK_PREFIX = "srs:"  # of the external_key of a frame task an approval made (frame_task_key)


# The node of the knowledge graph each kind of coded item is: the plugin srs declares them, the plugin tasks links
# tasks to them (evo_agents.hub.kg.sources.plugins). A screen is a section of its document, no node of its own.
KG_NODE_KINDS = {"use_case": "UseCase", "business_rule": "Requirement", "nfr": "Requirement", "cbr": "Requirement"}


def kg_node_id(kind: str, code: str | None) -> str | None:
    """The id of the node of the knowledge graph an item of ``kind`` with ``code`` is: the id the link stage gives a
    mention of the code, ``<kind>:<code>`` with whitespace runs as one space (``usecase:UC ORD-1``,
    ``requirement:BR ORD1-2``); None for a kind that is no node, or an item without a code."""
    node = KG_NODE_KINDS.get(kind)
    return f"{node.lower()}:{' '.join(code.split())}" if node and code and code.strip() else None


def frame_task_key(slug: str, version: int, code: str) -> str:
    """The external_key of the frame task of use case ``code``, new in version ``version`` of document ``slug``:
    ``srs:order-flow:3:UC ORD-1``, whitespace runs of the code as one space. A second approval of the same version
    finds the task by it, and the plugin tasks knows a frame task by its prefix (FRAME_TASK_PREFIX)."""
    return f"{FRAME_TASK_PREFIX}{slug}:{version}:{' '.join(code.split())}"


def code_key(code: str) -> str:
    """The form two codes are compared in, as srs_codes.code_key holds it: whitespace runs as one space, case folded.
    The plugin tasks finds an item by code in this form too."""
    return " ".join(code.split()).casefold()


@dataclass(frozen=True)
class SrsTables:
    """The tables of the core plugin srs, by what each holds."""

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
        Column("field", Text),  # 0227: the part of the item a passage is in (body, a field's name, steps)
        Column("quote", Text),  # 0227: the passage as the reader selected it; null for a whole item
        Column("prefix", Text),  # 0227: the text just before the passage
        Column("suffix", Text),  # 0227: the text just after it
        Column("start_offset", Integer),  # 0227: where the passage starts in its part
        Column("ask_run_id", BigInteger),  # 0227: the run of @ba the comment asked to answer the thread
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
        Column("commit_authors", JSONB, nullable=False, server_default="[]"),  # 0070
        Column("options", JSONB, nullable=False, server_default="[]"),  # 0225: the choices members pick from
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
    """The tables of the core plugin srs, added to ``metadata`` (which holds projects, users, runs and chats
    already)."""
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
