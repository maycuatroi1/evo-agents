import { relations, sql } from "drizzle-orm";
import {
  bigint,
  boolean,
  doublePrecision,
  index,
  integer,
  jsonb,
  pgEnum,
  pgTable,
  primaryKey,
  text,
  timestamp,
  uniqueIndex,
  uuid,
} from "drizzle-orm/pg-core";
import type { StandardKind } from "../lib/brain/check";
import type { Applied, CuratorStep, CycleStatus, Pattern, Proposal, ReadStats, Replay, Signal, TestItem } from "../lib/curator/loop";
import type { DlpCheck } from "../lib/review/dlp-check";
import type { Approval } from "../lib/connectors/governance";
import type { RouteTarget } from "../lib/connectors/registry";
import type { AssetOrigin, Provenance, Rights, UnlicensedPolicy } from "../lib/assets/rights";
import type { TextStatus } from "../lib/docs/extract";
import type { KnowledgeStatus } from "../lib/knowledge/lifecycle";
import type { ReviewConfigPatch } from "../lib/review/config";
import type { GateKey } from "../lib/review/gates";
import type { Brain } from "../lib/brain/document";
import type { DriveProvider, DriveScope } from "../lib/drive/model";
import type { PilotBaseline, PilotTargets } from "../lib/pilot/metrics";
import type { AtLimit, BudgetLevel, Period } from "../lib/budgets/model";
import type { ComplianceResult } from "../lib/skills/compliance";
import type { EvalRun } from "../lib/skills/evals";
import type { Category, SkillFile } from "../lib/skills/format";
import type { SkillStatus, SourceKind, VersionOrigin, VersionStatus } from "../lib/skills/model";
import type { CrewRole } from "../lib/crew/roles";
import type { Check, DryOutcome, DryRun, OnViolation, RuleKind, RuleScope, RuleStatus, RuleSubtype, RuleTranslationRun } from "../lib/rules/model";

// Every table below the brand space carries space_id: access is granted per space through space_members, so a
// person sees the campaigns, assets and knowledge of the spaces they belong to and of no other.

const id = () => uuid("id").primaryKey().default(sql`gen_random_uuid()`);
const createdAt = () => timestamp("created_at", { withTimezone: true }).notNull().defaultNow();

export const spaceRole = pgEnum("space_role", ["viewer", "member", "team_lead", "creative_director", "cmo"]);
export const createStep = pgEnum("create_step", ["context", "research", "empathy", "angle", "translate", "execute"]);
export const assetStatus = pgEnum("asset_status", ["uploading", "ready", "aborted"]);
export const pinKind = pgEnum("pin_kind", ["frame", "timecode"]);
export const decision = pgEnum("decision", ["approved", "changes_requested"]);

export const workspaceRole = pgEnum("workspace_role", ["admin", "author", "reader"]);
export const memberStatus = pgEnum("member_status", ["active", "invited", "deactivated"]);

// Sign-in (Better Auth, src/lib/auth): the organization's people, their sessions, credentials and TOTP secrets live in
// the organization's own database. The JS names are Better Auth's field names, which its Drizzle adapter reads.
const authStamp = (name: string) => timestamp(name, { withTimezone: true }).notNull().defaultNow();

export const authUsers = pgTable("auth_users", {
  id: text("id").primaryKey(),
  name: text("name").notNull(),
  email: text("email").notNull().unique(),
  emailVerified: boolean("email_verified").notNull().default(false),
  image: text("image"),
  twoFactorEnabled: boolean("two_factor_enabled").default(false),
  createdAt: authStamp("created_at"),
  updatedAt: authStamp("updated_at"),
});

export const authSessions = pgTable(
  "auth_sessions",
  {
    id: text("id").primaryKey(),
    token: text("token").notNull().unique(),
    expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
    ipAddress: text("ip_address"),
    userAgent: text("user_agent"),
    userId: text("user_id")
      .notNull()
      .references(() => authUsers.id, { onDelete: "cascade" }),
    createdAt: authStamp("created_at"),
    updatedAt: authStamp("updated_at"),
  },
  (t) => [index("auth_sessions_user_idx").on(t.userId)],
);

export const authAccounts = pgTable(
  "auth_accounts",
  {
    id: text("id").primaryKey(),
    accountId: text("account_id").notNull(),
    providerId: text("provider_id").notNull(),
    userId: text("user_id")
      .notNull()
      .references(() => authUsers.id, { onDelete: "cascade" }),
    accessToken: text("access_token"),
    refreshToken: text("refresh_token"),
    idToken: text("id_token"),
    accessTokenExpiresAt: timestamp("access_token_expires_at", { withTimezone: true }),
    refreshTokenExpiresAt: timestamp("refresh_token_expires_at", { withTimezone: true }),
    scope: text("scope"),
    /** The password's hash (scrypt), on the "credential" account; never the password. */
    password: text("password"),
    createdAt: authStamp("created_at"),
    updatedAt: authStamp("updated_at"),
  },
  (t) => [index("auth_accounts_user_idx").on(t.userId)],
);

export const authVerifications = pgTable(
  "auth_verifications",
  {
    id: text("id").primaryKey(),
    identifier: text("identifier").notNull(),
    value: text("value").notNull(),
    expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
    createdAt: authStamp("created_at"),
    updatedAt: authStamp("updated_at"),
  },
  (t) => [index("auth_verifications_identifier_idx").on(t.identifier)],
);

export const authTwoFactors = pgTable(
  "auth_two_factors",
  {
    id: text("id").primaryKey(),
    /** The TOTP secret, encrypted with the organization's auth secret. */
    secret: text("secret").notNull(),
    /** The backup codes, encrypted likewise. */
    backupCodes: text("backup_codes").notNull(),
    userId: text("user_id")
      .notNull()
      .references(() => authUsers.id, { onDelete: "cascade" }),
    verified: boolean("verified").default(true),
    failedVerificationCount: integer("failed_verification_count").default(0),
    lockedUntil: timestamp("locked_until", { withTimezone: true }),
  },
  (t) => [index("auth_two_factors_user_idx").on(t.userId)],
);

export const authRateLimits = pgTable("auth_rate_limits", {
  id: text("id").primaryKey(),
  key: text("key").notNull().unique(),
  count: integer("count").notNull(),
  lastRequest: bigint("last_request", { mode: "number" }).notNull(),
});

/** Failed password sign-ins per address, which lock the account for a while after too many, whatever the client's IP. */
export const authSignInFailures = pgTable("auth_sign_in_failures", {
  email: text("email").primaryKey(),
  count: integer("count").notNull().default(0),
  windowStart: timestamp("window_start", { withTimezone: true }).notNull().defaultNow(),
  lockedUntil: timestamp("locked_until", { withTimezone: true }),
});

/** The organization's sign-in policy: one row, id 1. */
export const authPolicy = pgTable("auth_policy", {
  id: integer("id").primaryKey().default(1),
  /** Every member who signs in with a password must set up TOTP before reaching the workspace. */
  mfaRequired: boolean("mfa_required").notNull().default(false),
  /** Members sign in through the organization's SSO alone; its admins may still use a password, with TOTP. */
  ssoRequired: boolean("sso_required").notNull().default(false),
  updatedBy: text("updated_by"),
  updatedAt: authStamp("updated_at"),
});

/** The hub session behind a sign-in session, sealed under the organization's key: the hub token never leaves the
 * server, and nothing Better Auth returns carries it. */
export const hubSessions = pgTable("hub_sessions", {
  authSessionId: text("auth_session_id")
    .primaryKey()
    .references(() => authSessions.id, { onDelete: "cascade" }),
  sealed: text("sealed").notNull(),
  login: text("login").notNull(),
  expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
});

export const members = pgTable("members", {
  id: id(),
  hubLogin: text("hub_login").notNull().unique(),
  displayName: text("display_name").notNull(),
  /** The role in the whole workspace, on top of the role in each brand space: a reader writes in no space. */
  workspaceRole: workspaceRole("workspace_role").notNull().default("author"),
  status: memberStatus("status").notNull().default("active"),
  /** "sso" when the role follows the IdP groups at each sign-in, "invite" when an admin set it by hand. */
  source: text("source").$type<"sso" | "invite">().notNull().default("sso"),
  email: text("email"),
  /** The IdP groups of the last sign-in, as the claim gave them. */
  ssoGroups: jsonb("sso_groups").$type<string[]>().notNull().default([]),
  lastSignInAt: timestamp("last_sign_in_at", { withTimezone: true }),
  /** The person's sign-in account (Better Auth's user), once they have one. */
  authUserId: text("auth_user_id")
    .unique()
    .references(() => authUsers.id, { onDelete: "set null" }),
  /** The subject the hub knows this person by, fixed at their first hub session and sent at every one after, so a
   * password sign-in and an SSO sign-in reach the same hub login. */
  hubSubject: text("hub_subject").unique(),
  /** A member brought in from a deployment of one organization (pnpm org:import) before subjects were kept: the hub
   * knows them by their IdP's `sub`, which their first SSO sign-in fixes. Until then no other subject goes to the hub. */
  awaitsIdpSubject: boolean("awaits_idp_subject").notNull().default(false),
  deactivatedAt: timestamp("deactivated_at", { withTimezone: true }),
  createdAt: createdAt(),
});

export const spaces = pgTable("spaces", {
  id: id(),
  slug: text("slug").notNull().unique(),
  name: text("name").notNull(),
  hubProject: text("hub_project"),
  presetId: text("preset_id"),
  // What an outside agency charges per deliverable of a format, from the preset: the dashboard's saving estimate.
  outsourceCosts: jsonb("outsource_costs").$type<OutsourceCosts>().notNull().default({ currency: "", perFormat: {} }),
  // The two-way sync of the brain with the hub's document brand-brain-<slug>: the hash and hub version last synced.
  brainSyncedHash: text("brain_synced_hash"),
  brainSyncedVersion: integer("brain_synced_version"),
  brainSyncedAt: timestamp("brain_synced_at", { withTimezone: true }),
  /** The hub group chat whose members are the space's members: `chat:<id>` is the audience of its graph documents. */
  hubChatId: integer("hub_chat_id"),
  /** When the space's typed documents were last written to the enterprise graph. */
  graphSyncedAt: timestamp("graph_synced_at", { withTimezone: true }),
  /** What a call does with an asset whose rights are not set: warn lets it through and flags it, block refuses it. */
  unlicensedPolicy: text("unlicensed_policy").$type<UnlicensedPolicy>().notNull().default("warn"),
  /** The rights a file copied from a company drive gets; null: none, someone fills them in the catalog. */
  defaultRights: jsonb("default_rights").$type<Rights | null>(),
  /** The sign-off chain and the gates of the space's campaigns; null parts take the defaults (review/config.ts). */
  reviewConfig: jsonb("review_config").$type<ReviewConfigPatch | null>(),
  createdAt: createdAt(),
});

export interface OutsourceCosts {
  currency: string;
  perFormat: Record<string, number>;
}

export const spaceMembers = pgTable(
  "space_members",
  {
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    memberId: uuid("member_id").notNull().references(() => members.id, { onDelete: "cascade" }),
    role: spaceRole("role").notNull().default("member"),
    teamSlug: text("team_slug"),
    /** Given by an IdP group mapping at sign-in, and taken back at the sign-in that no longer carries the group. */
    viaSso: boolean("via_sso").notNull().default(false),
  },
  (t) => [primaryKey({ columns: [t.spaceId, t.memberId] })],
);

export const teams = pgTable(
  "teams",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    slug: text("slug").notNull(),
    name: text("name").notNull(),
  },
  (t) => [uniqueIndex("teams_space_slug").on(t.spaceId, t.slug)],
);

export const knowledgeLayers = pgTable(
  "knowledge_layers",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    layer: integer("layer").notNull(),
    title: text("title").notNull(),
    body: text("body").notNull(),
    // The lifecycle (src/lib/knowledge/lifecycle.ts): a layer here is the approved one; an edit waits in brain_drafts.
    status: text("status").$type<KnowledgeStatus>().notNull().default("approved"),
    validFrom: timestamp("valid_from", { withTimezone: true }),
    validUntil: timestamp("valid_until", { withTimezone: true }),
    reviewedBy: uuid("reviewed_by").references(() => members.id),
    reviewedAt: timestamp("reviewed_at", { withTimezone: true }),
  },
  (t) => [uniqueIndex("knowledge_layers_space_layer").on(t.spaceId, t.layer)],
);

/** The brain's edit waiting for the Creative Director: one per space, made by an edit here or a pull from the hub. The
 * live tables keep the approved brain, which is all the agents read and all a sync pushes. */
export const brainDrafts = pgTable("brain_drafts", {
  spaceId: uuid("space_id")
    .primaryKey()
    .references(() => spaces.id, { onDelete: "cascade" }),
  brain: jsonb("brain").$type<Brain>().notNull(),
  /** The hash of the approved brain the draft was made from. */
  base: text("base").notNull(),
  status: text("status").$type<"draft" | "in_review">().notNull().default("draft"),
  source: text("source").$type<"workspace" | "hub">().notNull().default("workspace"),
  /** The hub version a pulled draft came from, recorded as synced when it is approved. */
  hubVersion: integer("hub_version"),
  validFrom: timestamp("valid_from", { withTimezone: true }),
  validUntil: timestamp("valid_until", { withTimezone: true }),
  createdBy: uuid("created_by").references(() => members.id),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

/** A document attached to the space's knowledge: its text extracted from an asset or a Drive file. The agents read
 * it only when approved and inside its window; an edit is a new draft that supersedes the approved one when approved. */
export const knowledgeDocs = pgTable(
  "knowledge_docs",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    assetId: uuid("asset_id").references(() => assets.id, { onDelete: "set null" }),
    driveFileId: uuid("drive_file_id").references(() => driveFiles.id, { onDelete: "set null" }),
    title: text("title").notNull(),
    text: text("text").notNull().default(""),
    textStatus: text("text_status").$type<TextStatus>().notNull().default("ok"),
    status: text("status").$type<KnowledgeStatus>().notNull().default("approved"),
    validFrom: timestamp("valid_from", { withTimezone: true }),
    validUntil: timestamp("valid_until", { withTimezone: true }),
    reviewedBy: uuid("reviewed_by").references(() => members.id),
    reviewedAt: timestamp("reviewed_at", { withTimezone: true }),
    /** The approved document this draft replaces when approved. */
    supersedes: uuid("supersedes"),
    /** When its source was deleted: it leaves the prompt. */
    removedAt: timestamp("removed_at", { withTimezone: true }),
    createdBy: uuid("created_by").references(() => members.id),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [index("knowledge_docs_space").on(t.spaceId, t.status)],
);

export const bannedTerms = pgTable(
  "banned_terms",
  {
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    term: text("term").notNull(),
    reason: text("reason"),
  },
  (t) => [primaryKey({ columns: [t.spaceId, t.term] })],
);

export const leadershipStandards = pgTable(
  "leadership_standards",
  {
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    code: text("code").notNull(),
    label: text("label").notNull(),
    kind: text("kind").$type<StandardKind>().notNull(),
    value: text("value").notNull(),
  },
  (t) => [primaryKey({ columns: [t.spaceId, t.code] })],
);

export const popPrompts = pgTable(
  "pop_prompts",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    slug: text("slug").notNull(),
    version: integer("version").notNull().default(1),
    sop: text("sop"),
    teamSlug: text("team_slug"),
    purpose: text("purpose").notNull(),
    organizationContext: text("organization_context").notNull(),
    promptDetail: text("prompt_detail").notNull(),
    reuseCount: integer("reuse_count").notNull().default(0),
    note: text("note"),
    // A new version is a draft the Creative Director approves before it is used; the rows before this were approved.
    status: text("status").$type<KnowledgeStatus>().notNull().default("approved"),
    validFrom: timestamp("valid_from", { withTimezone: true }),
    validUntil: timestamp("valid_until", { withTimezone: true }),
    reviewedBy: uuid("reviewed_by").references(() => members.id),
    reviewedAt: timestamp("reviewed_at", { withTimezone: true }),
    createdBy: uuid("created_by").references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("pop_prompts_space_slug_version").on(t.spaceId, t.slug, t.version)],
);

export const campaigns = pgTable(
  "campaigns",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    title: text("title").notNull(),
    sop: text("sop").notNull(),
    status: text("status").notNull().default("draft"),
    /** The hub's last DLP inspection of the live versions' text, kept with the hash of that text: a view of the review
     * reads it instead of asking the hub again. */
    dlpCheck: jsonb("dlp_check").$type<DlpCheck>(),
    /** The campaign's own sign-off chain or gates, over its space's; null: the space's. */
    reviewConfig: jsonb("review_config").$type<ReviewConfigPatch | null>(),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [index("campaigns_space").on(t.spaceId)],
);

export const creativeSteps = pgTable(
  "creative_steps",
  {
    id: id(),
    campaignId: uuid("campaign_id").notNull().references(() => campaigns.id, { onDelete: "cascade" }),
    step: createStep("step").notNull(),
    payload: jsonb("payload").$type<Record<string, unknown>>().notNull().default({}),
    score: integer("score"),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("creative_steps_campaign_step").on(t.campaignId, t.step)],
);

export const assets = pgTable(
  "assets",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    objectKey: text("object_key").notNull().unique(),
    name: text("name").notNull(),
    contentType: text("content_type").notNull(),
    size: bigint("size", { mode: "number" }),
    status: assetStatus("status").notNull().default("uploading"),
    uploadId: text("upload_id"),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    createdAt: createdAt(),
    /** Where the file came from: uploaded by a person, made by a connector call, or copied from a company drive. */
    origin: text("origin").$type<AssetOrigin>().notNull().default("upload"),
    tags: jsonb("tags").$type<string[]>().notNull().default([]),
    // The usage rights (src/lib/assets/rights.ts): no licence is no rights set; a licence without an expiry is
    // perpetual. An asset whose rights are not set or ran out enters no flow and no new version.
    licence: text("licence"),
    rightsExpiresAt: timestamp("rights_expires_at", { withTimezone: true }),
    channels: jsonb("channels").$type<string[]>().notNull().default([]),
    regions: jsonb("regions").$type<string[]>().notNull().default([]),
    rightsSetBy: text("rights_set_by"),
    rightsSetAt: timestamp("rights_set_at", { withTimezone: true }),
    /** The image shows a person: it needs a model release before it enters a new version. */
    showsPeople: boolean("shows_people").notNull().default(false),
    /** The signed consent of the people shown: its reference or file name. */
    modelRelease: text("model_release"),
    /** How a generated or imported asset was made: the flow, node, model and redacted prompt, or the source drive. */
    provenance: jsonb("provenance").$type<Provenance | null>(),
    /** The text of a document (PDF, DOCX, TXT, MD), extracted on upload or import (src/lib/docs/extract.ts). */
    text: text("text"),
    textStatus: text("text_status").$type<TextStatus>(),
    textExtractedAt: timestamp("text_extracted_at", { withTimezone: true }),
  },
  (t) => [index("assets_space").on(t.spaceId)],
);

/** A named set of a space's assets; an asset may be in several. */
export const assetCollections = pgTable(
  "asset_collections",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    name: text("name").notNull(),
    createdBy: text("created_by").notNull(),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("asset_collections_space_name").on(t.spaceId, t.name)],
);

export const assetCollectionItems = pgTable(
  "asset_collection_items",
  {
    collectionId: uuid("collection_id").notNull().references(() => assetCollections.id, { onDelete: "cascade" }),
    assetId: uuid("asset_id").notNull().references(() => assets.id, { onDelete: "cascade" }),
    addedAt: timestamp("added_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [primaryKey({ columns: [t.collectionId, t.assetId] }), index("asset_collection_items_asset").on(t.assetId)],
);

export const deliverableVersions = pgTable(
  "deliverable_versions",
  {
    id: id(),
    campaignId: uuid("campaign_id").notNull().references(() => campaigns.id, { onDelete: "cascade" }),
    version: integer("version").notNull(),
    format: text("format").notNull().default("kv"),
    assetId: uuid("asset_id").references(() => assets.id),
    body: text("body"),
    note: text("note"),
    reverted: boolean("reverted").notNull().default(false),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("deliverable_versions_campaign_version").on(t.campaignId, t.version)],
);

export const reviewPins = pgTable(
  "review_pins",
  {
    id: id(),
    versionId: uuid("version_id").notNull().references(() => deliverableVersions.id, { onDelete: "cascade" }),
    kind: pinKind("kind").notNull(),
    x: integer("x"),
    y: integer("y"),
    timeMs: integer("time_ms"),
    body: text("body").notNull(),
    resolved: integer("resolved").notNull().default(0),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [index("review_pins_version").on(t.versionId)],
);

export const promptUses = pgTable(
  "prompt_uses",
  {
    id: id(),
    promptId: uuid("prompt_id").notNull().references(() => popPrompts.id, { onDelete: "cascade" }),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    memberId: uuid("member_id").notNull().references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [index("prompt_uses_campaign").on(t.campaignId)],
);

// One signature of the three-level sign-off: a round of a campaign, on the live versions (heads) the signer saw.
export const reviewHistory = pgTable(
  "review_history",
  {
    id: id(),
    campaignId: uuid("campaign_id").notNull().references(() => campaigns.id, { onDelete: "cascade" }),
    round: integer("round").notNull().default(1),
    heads: jsonb("heads").$type<string[]>().notNull().default([]),
    versionId: uuid("version_id").references(() => deliverableVersions.id, { onDelete: "set null" }),
    /** The key of the chain level signed; the three fixed tiers of before keep their keys in the default chain. */
    tier: text("tier").notNull(),
    /** The level's label when it was signed. */
    label: text("label"),
    decision: decision("decision").notNull(),
    /** The approval of the chain's last level, which approved the campaign. */
    final: boolean("final").notNull().default(false),
    note: text("note"),
    actorId: uuid("actor_id").notNull().references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("review_history_campaign_round_tier").on(t.campaignId, t.round, t.tier)],
);

/** The review agent's score of one judgement gate of a campaign, on the live versions it read, and the person who
 * confirmed or overruled it. Asking again replaces it. */
export const gateJudgements = pgTable(
  "gate_judgements",
  {
    id: id(),
    campaignId: uuid("campaign_id").notNull().references(() => campaigns.id, { onDelete: "cascade" }),
    gate: text("gate").$type<GateKey>().notNull(),
    heads: jsonb("heads").$type<string[]>().notNull().default([]),
    score: integer("score").notNull(),
    passed: boolean("passed").notNull(),
    reason: text("reason").notNull(),
    taskId: text("task_id"),
    askedBy: uuid("asked_by").references(() => members.id),
    confirmedBy: uuid("confirmed_by").references(() => members.id),
    confirmedPassed: boolean("confirmed_passed"),
    confirmNote: text("confirm_note"),
    confirmedAt: timestamp("confirmed_at", { withTimezone: true }),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("gate_judgements_campaign_gate").on(t.campaignId, t.gate)],
);

export const curatorCycles = pgTable(
  "curator_cycles",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    step: text("step").$type<CuratorStep>().notNull().default("capture"),
    status: text("status").$type<CycleStatus>().notNull().default("open"),
    signals: jsonb("signals").$type<Signal[]>().notNull().default([]),
    patterns: jsonb("patterns").$type<Pattern[]>().notNull().default([]),
    proposal: jsonb("proposal").$type<Proposal | null>(),
    testSet: jsonb("test_set").$type<TestItem[]>().notNull().default([]),
    replay: jsonb("replay").$type<Replay | null>(),
    /** What the capture read of the thread history. */
    read: jsonb("read").$type<ReadStats | null>(),
    /** What the approval wrote, which the undo takes back. */
    applied: jsonb("applied").$type<Applied | null>(),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    decidedBy: uuid("decided_by").references(() => members.id),
    createdAt: createdAt(),
    decidedAt: timestamp("decided_at", { withTimezone: true }),
    revertedBy: uuid("reverted_by").references(() => members.id),
    revertedAt: timestamp("reverted_at", { withTimezone: true }),
  },
  (t) => [
    index("curator_cycles_space").on(t.spaceId),
    // One open cycle per space: two captures at once would apply the same notes twice.
    uniqueIndex("curator_cycles_one_open").on(t.spaceId).where(sql`${t.status} = 'open'`),
  ],
);

// Brand locks and rules (src/lib/rules/model.ts): the words as written, Brand Guardian's translation into checks and
// its dry run, and who approved it. Only an active rule binds the review and the connector calls.
export const brandRules = pgTable(
  "brand_rules",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    kind: text("kind").$type<RuleKind>().notNull(),
    subtype: text("subtype").$type<RuleSubtype>().notNull(),
    title: text("title").notNull(),
    text: text("text").notNull(),
    scope: jsonb("scope").$type<RuleScope[]>().notNull().default(["all"]),
    onViolation: text("on_violation").$type<OnViolation>().notNull().default("block"),
    status: text("status").$type<RuleStatus>().notNull().default("translating"),
    checks: jsonb("checks").$type<Check[]>().notNull().default([]),
    assetIds: jsonb("asset_ids").$type<string[]>().notNull().default([]),
    translation: jsonb("translation").$type<RuleTranslationRun | null>(),
    dryRun: jsonb("dry_run").$type<DryRun | null>(),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    approvedBy: uuid("approved_by").references(() => members.id),
    approvedAt: timestamp("approved_at", { withTimezone: true }),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [index("brand_rules_space").on(t.spaceId)],
);

// What a rule found on a version, one row per source: `review` is what the review found, kept for the 30-day count;
// `image` is an image check's verdict, asked as a governed call that runs Brand Guardian on the hub, with its task run
// while it has not answered.
export const brandRuleHits = pgTable(
  "brand_rule_hits",
  {
    id: id(),
    ruleId: uuid("rule_id").notNull().references(() => brandRules.id, { onDelete: "cascade" }),
    versionId: uuid("version_id").notNull().references(() => deliverableVersions.id, { onDelete: "cascade" }),
    campaignId: uuid("campaign_id").notNull().references(() => campaigns.id, { onDelete: "cascade" }),
    source: text("source").$type<"review" | "image">().notNull().default("review"),
    outcome: text("outcome").$type<DryOutcome>().notNull(),
    detail: text("detail"),
    /** An image check's governed call and the hub task run it started. */
    callId: uuid("call_id"),
    taskId: text("task_id"),
    createdAt: createdAt(),
  },
  (t) => [index("brand_rule_hits_rule").on(t.ruleId, t.createdAt), uniqueIndex("brand_rule_hits_once").on(t.ruleId, t.versionId, t.source)],
);

// The agentic runtime: one thread per campaign, its AG-UI events kept in order for audit and replay. `last_seq` is
// given out under the thread's row lock, so the events of a thread commit in seq order with none missing below.
export const threads = pgTable("threads", {
  id: id(),
  campaignId: uuid("campaign_id").notNull().unique().references(() => campaigns.id, { onDelete: "cascade" }),
  spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
  /** The campaign's shared state, as STATE_SNAPSHOT sends it and each STATE_DELTA moves it. */
  state: jsonb("state").$type<Record<string, unknown>>().notNull().default({}),
  /** What the runtime keeps to itself: the cursor and translator of each hub run it reads. */
  internal: jsonb("internal").$type<Record<string, unknown>>().notNull().default({}),
  lastSeq: integer("last_seq").notNull().default(0),
  /** When a replica last read the hub's runs for this thread: one reads at a time, whoever watches. */
  syncedAt: timestamp("synced_at", { withTimezone: true }),
  /** The hub session of whoever last started or resumed the crew, sealed under SESSION_KEY, with its end: the server
   * follows the crew's hub runs as that person while nobody watches the thread (src/lib/crew/driver.ts). */
  driver: jsonb("driver").$type<{ box: string; expiresAt: string } | null>(),
  createdAt: createdAt(),
});

export const threadEvents = pgTable(
  "thread_events",
  {
    threadId: uuid("thread_id").notNull().references(() => threads.id, { onDelete: "cascade" }),
    seq: integer("seq").notNull(),
    type: text("type").notNull(),
    event: jsonb("event").$type<Record<string, unknown>>().notNull(),
    /** Where it came from: `hub:<run>:<seq>` for a translated hub run event, `app` for the runtime's own. */
    source: text("source").notNull().default("app"),
    createdAt: createdAt(),
  },
  (t) => [primaryKey({ columns: [t.threadId, t.seq] })],
);

// The hub's Outbound Webhook deliveries: the id dedupes the hub's retries across every replica, and a NOTIFY carries
// the id to each replica's listener, which fans it out to its own browsers.
export const hubDeliveries = pgTable(
  "hub_deliveries",
  {
    id: text("id").primaryKey(),
    event: text("event").notNull(),
    project: text("project").notNull(),
    createdAt: text("created_at").notNull(),
    data: jsonb("data").$type<Record<string, unknown>>().notNull().default({}),
    receivedAt: timestamp("received_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [index("hub_deliveries_received").on(t.receivedAt)],
);

// The outside AI connectors (src/lib/connectors): what IT security and Legal decided about each, its key sealed under
// the organization's key (src/lib/tenant/keys.ts), the brand spaces it is on for, the Routing table, every call with its DLP result and cost,
// and the background jobs of the long ones (video, long voice).
export const connectorSettings = pgTable("connector_settings", {
  connector: text("connector").primaryKey(),
  region: text("region"),
  retainsPrompts: text("retains_prompts"),
  trainsOnData: text("trains_on_data"),
  ipIndemnity: text("ip_indemnity"),
  itApproval: jsonb("it_approval").$type<Approval | null>(),
  legalApproval: jsonb("legal_approval").$type<Approval | null>(),
  regionApproval: jsonb("region_approval").$type<Approval | null>(),
  /** YYYY-MM-DD. */
  reviewBy: text("review_by"),
  monthlyCapUsd: doublePrecision("monthly_cap_usd"),
  disabled: boolean("disabled").notNull().default(false),
  updatedBy: text("updated_by"),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

/** A connector's credential, AES-256-GCM sealed: never selected into a page or an answer, only opened for a call. */
export const connectorKeys = pgTable("connector_keys", {
  connector: text("connector").primaryKey(),
  box: text("box").notNull(),
  masterId: text("master_id").notNull(),
  addedBy: text("added_by").notNull(),
  addedAt: createdAt(),
  rotatedAt: timestamp("rotated_at", { withTimezone: true }),
});

export const connectorSpaces = pgTable(
  "connector_spaces",
  {
    connector: text("connector").notNull(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    enabled: boolean("enabled").notNull().default(true),
  },
  (t) => [primaryKey({ columns: [t.connector, t.spaceId] })],
);

export const connectorRoutes = pgTable("connector_routes", {
  slot: text("slot").primaryKey(),
  primary: jsonb("primary").$type<RouteTarget | null>(),
  fallback: jsonb("fallback").$type<RouteTarget | null>(),
  maxLevel: text("max_level").notNull().default("internal"),
  monthlyCapUsd: doublePrecision("monthly_cap_usd"),
  updatedBy: text("updated_by"),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

export const connectorCalls = pgTable(
  "connector_calls",
  {
    id: id(),
    connector: text("connector").notNull(),
    model: text("model").notNull(),
    slot: text("slot"),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    /** ok, sandbox, pending, blocked (by DLP), refused (by the gate), error. */
    status: text("status").notNull(),
    mode: text("mode"),
    dlpMode: text("dlp_mode"),
    dlpFindings: jsonb("dlp_findings").$type<{ kind: string; count: number }[]>().notNull().default([]),
    /** The start of the text that left, as the DLP policy cleared it: masked where it masked. */
    excerpt: text("excerpt"),
    costUsd: doublePrecision("cost_usd").notNull().default(0),
    durationMs: integer("duration_ms"),
    reason: text("reason"),
    message: text("message"),
    /** connector:model of the primary this call fell back from. */
    fallbackFrom: text("fallback_from"),
    /** Whose key the call went out with: the organization's own ("org") or the platform's ("platform"). */
    source: text("source").notNull().default("org"),
    assetIds: jsonb("asset_ids").$type<string[]>().notNull().default([]),
    createdBy: text("created_by").notNull(),
    createdAt: createdAt(),
  },
  (t) => [
    index("connector_calls_connector").on(t.connector, t.createdAt),
    index("connector_calls_space").on(t.spaceId, t.createdAt),
    index("connector_calls_slot").on(t.slot, t.createdAt),
  ],
);

export const connectorJobs = pgTable(
  "connector_jobs",
  {
    id: id(),
    callId: uuid("call_id").notNull().references(() => connectorCalls.id, { onDelete: "cascade" }),
    connector: text("connector").notNull(),
    model: text("model").notNull(),
    request: jsonb("request").$type<Record<string, unknown>>().notNull(),
    handle: text("handle"),
    /** queued, running, done, failed. */
    status: text("status").notNull().default("queued"),
    progress: doublePrecision("progress"),
    attempts: integer("attempts").notNull().default(0),
    nextPollAt: timestamp("next_poll_at", { withTimezone: true }).notNull().defaultNow(),
    leaseUntil: timestamp("lease_until", { withTimezone: true }),
    /** Set by each claim: a worker's write lands only while the job is still its own. */
    leaseToken: uuid("lease_token"),
    /** SHA-256 of the token in the provider's callback URL. */
    webhookTokenHash: text("webhook_token_hash"),
    error: text("error"),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    /** Null once the member is removed: the job then fails, its media has no one to belong to. */
    createdBy: uuid("created_by").references(() => members.id, { onDelete: "set null" }),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [index("connector_jobs_due").on(t.status, t.nextPollAt)],
);

// The Video screen: one cut per campaign, its timeline kept whole as JSON (shots with their versions, voice-over and
// music) and moved under its row lock; `revision` counts the changes, so a render names the cut it was made from.
export const videoCuts = pgTable("video_cuts", {
  id: id(),
  campaignId: uuid("campaign_id").notNull().unique().references(() => campaigns.id, { onDelete: "cascade" }),
  spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
  aspect: text("aspect").notNull().default("9:16"),
  timeline: jsonb("timeline").$type<Record<string, unknown>>().notNull(),
  revision: integer("revision").notNull().default(0),
  createdBy: uuid("created_by").notNull().references(() => members.id),
  createdAt: createdAt(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

/** A note pinned at a second of the cut, by a person or by the crew. */
export const videoPins = pgTable(
  "video_pins",
  {
    id: id(),
    cutId: uuid("cut_id").notNull().references(() => videoCuts.id, { onDelete: "cascade" }),
    timeMs: integer("time_ms").notNull(),
    body: text("body").notNull(),
    /** The agent that pinned it; null for a person. */
    agent: text("agent"),
    resolved: boolean("resolved").notNull().default(false),
    createdBy: uuid("created_by").references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [index("video_pins_cut").on(t.cutId)],
);

export const renderStatus = pgEnum("render_status", ["queued", "running", "done", "failed"]);

/** An MP4 export of a cut: the render service makes it from presigned addresses, and the result is a new asset. */
export const renderJobs = pgTable(
  "render_jobs",
  {
    id: id(),
    cutId: uuid("cut_id").notNull().references(() => videoCuts.id, { onDelete: "cascade" }),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    aspect: text("aspect").notNull(),
    revision: integer("revision").notNull(),
    status: renderStatus("status").notNull().default("queued"),
    progress: integer("progress").notNull().default(0),
    assetId: uuid("asset_id").notNull().references(() => assets.id),
    error: text("error"),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    createdAt: createdAt(),
    startedAt: timestamp("started_at", { withTimezone: true }),
    finishedAt: timestamp("finished_at", { withTimezone: true }),
  },
  (t) => [index("render_jobs_cut").on(t.cutId)],
);

// The typed documents the app wrote to the enterprise graph (the docs feature of the shared hub project), one row per
// slug: what it declared, so a sync writes only what changed and the Graph screen knows which links a node declared.
// `space_id` is null for a document of the whole enterprise (a team member).
export const kgDocs = pgTable(
  "kg_docs",
  {
    slug: text("slug").primaryKey(),
    spaceId: uuid("space_id").references(() => spaces.id, { onDelete: "cascade" }),
    kind: text("kind").notNull(),
    /** The app row it renders: a campaign, version, review signature, member or the space itself. */
    entityId: text("entity_id").notNull(),
    links: jsonb("links").$type<Record<string, string[]>>().notNull().default({}),
    level: text("level").notNull(),
    audience: jsonb("audience").$type<string[]>().notNull().default([]),
    hash: text("hash").notNull(),
    version: integer("version").notNull(),
    syncedAt: timestamp("synced_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [index("kg_docs_space").on(t.spaceId)],
);

export const spacesRelations = relations(spaces, ({ many }) => ({
  members: many(spaceMembers),
  campaigns: many(campaigns),
  assets: many(assets),
}));

// Access admin (the Access screen). A permission resolves from the person's override, then their workspace role,
// then the account default, then the built-in default of src/lib/access/model.ts: `subject` is "" for the account,
// the role for a role, the member's id for a person.
export const permissionLevel = pgEnum("permission_level", ["account", "role", "user"]);

export const permissionSettings = pgTable(
  "permission_settings",
  {
    level: permissionLevel("level").notNull(),
    subject: text("subject").notNull(),
    permission: text("permission").notNull(),
    allowed: boolean("allowed").notNull(),
    updatedBy: text("updated_by").notNull(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [primaryKey({ columns: [t.level, t.subject, t.permission] })],
);

/** An IdP group claim mapped to a workspace role and, optionally, a role in one brand space. */
export const ssoGroupMappings = pgTable(
  "sso_group_mappings",
  {
    id: id(),
    claim: text("claim").notNull(),
    workspaceRole: workspaceRole("workspace_role").notNull(),
    spaceId: uuid("space_id").references(() => spaces.id, { onDelete: "cascade" }),
    spaceRole: spaceRole("space_role"),
    createdBy: text("created_by").notNull(),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("sso_group_mappings_claim_space").on(t.claim, sql`coalesce(${t.spaceId}::text, '')`)],
);

/** The SSO plugin's own table of providers, which it requires to exist. It stays empty: the organization's connections
 * are kept in sso_connections and handed to the plugin as its defaults, and the plugin's routes that would write here
 * are closed (src/lib/auth/instance.ts). */
export const ssoProviders = pgTable("sso_providers", {
  id: text("id").primaryKey(),
  issuer: text("issuer").notNull(),
  oidcConfig: text("oidc_config"),
  samlConfig: text("saml_config"),
  userId: text("user_id").references(() => authUsers.id, { onDelete: "cascade" }),
  providerId: text("provider_id").notNull().unique(),
  organizationId: text("organization_id"),
  domain: text("domain").notNull(),
});

/** The organization's own identity providers: one OIDC and one SAML connection at most, each tested by an admin
 * before it is enabled. The OIDC client secret is sealed under the organization's data key. */
export const ssoConnections = pgTable("sso_connections", {
  /** The Better Auth provider id, "oidc" or "saml": also the last part of the callback and ACS URLs. */
  id: text("id").$type<"oidc" | "saml">().primaryKey(),
  issuer: text("issuer"),
  clientId: text("client_id"),
  /** sealSecret(dataKey, "sso-client-secret:oidc", secret); never returned by any route. */
  clientSecretSealed: text("client_secret_sealed"),
  /** The IdP's SAML metadata XML, as the admin pasted it. */
  idpMetadata: text("idp_metadata"),
  enabled: boolean("enabled").notNull().default(false),
  /** The last test sign-in through the connection while it was off: who came back, with which groups. */
  lastTest: jsonb("last_test").$type<SsoTestResult | null>(),
  updatedBy: text("updated_by").notNull(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

export interface SsoTestResult {
  at: string;
  ok: boolean;
  subject?: string;
  email?: string;
  name?: string;
  groups?: string[];
  error?: string;
}

/** An invitation by email: the link carries a random token, of which only an HMAC under the organization's key is
 * kept. Good once, for INVITE_DAYS, on the organization's own subdomain. */
export const invites = pgTable(
  "invites",
  {
    id: id(),
    tokenHash: text("token_hash").notNull().unique(),
    email: text("email").notNull(),
    name: text("name").notNull().default(""),
    workspaceRole: workspaceRole("workspace_role").notNull(),
    spaceId: uuid("space_id").references(() => spaces.id, { onDelete: "set null" }),
    spaceRole: spaceRole("space_role"),
    /** The member row held for the person until they accept. */
    memberId: uuid("member_id").references(() => members.id, { onDelete: "set null" }),
    invitedBy: text("invited_by").notNull(),
    expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
    acceptedAt: timestamp("accepted_at", { withTimezone: true }),
    revokedAt: timestamp("revoked_at", { withTimezone: true }),
    createdAt: createdAt(),
  },
  (t) => [index("invites_email").on(t.email)],
);

/** What was moved when a person was deactivated, so a reactivation within 30 days can move it back. */
export const deactivations = pgTable(
  "deactivations",
  {
    id: id(),
    memberId: uuid("member_id").notNull().references(() => members.id),
    heirId: uuid("heir_id").notNull().references(() => members.id),
    moved: jsonb("moved").$type<{ assets: string[]; campaigns: string[]; cuts: string[] }>().notNull(),
    keepName: boolean("keep_name").notNull(),
    formerName: text("former_name").notNull(),
    undoneAt: timestamp("undone_at", { withTimezone: true }),
    createdBy: text("created_by").notNull(),
    createdAt: createdAt(),
  },
  (t) => [index("deactivations_member").on(t.memberId)],
);

/** The audit log: rows are only ever added; the migration refuses UPDATE and DELETE on the table. The actor's name is
 * copied in, so the log reads the same after a person is renamed or deactivated. */
export const auditLog = pgTable(
  "audit_log",
  {
    id: bigint("id", { mode: "number" }).primaryKey().generatedAlwaysAsIdentity(),
    at: timestamp("at", { withTimezone: true }).notNull().defaultNow(),
    actorLogin: text("actor_login").notNull(),
    actorName: text("actor_name").notNull(),
    category: text("category").$type<"access" | "assets" | "budget" | "connector" | "mcp">().notNull(),
    action: text("action").notNull(),
    target: text("target").notNull(),
    result: text("result").$type<"ok" | "warn" | "bad">().notNull(),
    detail: jsonb("detail").$type<Record<string, unknown>>().notNull().default({}),
  },
  (t) => [index("audit_log_at").on(t.at), index("audit_log_category_at").on(t.category, t.at)],
);

/** A campaign's Flow: the node graph of its canvas. A change counts a revision; a run reads the graph of one. */
export const flows = pgTable("flows", {
  id: id(),
  campaignId: uuid("campaign_id").notNull().unique().references(() => campaigns.id, { onDelete: "cascade" }),
  spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
  graph: jsonb("graph").$type<Record<string, unknown>>().notNull(),
  revision: integer("revision").notNull().default(0),
  createdBy: uuid("created_by").notNull().references(() => members.id),
  createdAt: createdAt(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

/** One run of a Flow: each node's result, what the run was expected to cost and what its calls cost. */
export const flowRuns = pgTable(
  "flow_runs",
  {
    id: id(),
    flowId: uuid("flow_id").notNull().references(() => flows.id, { onDelete: "cascade" }),
    revision: integer("revision").notNull(),
    status: text("status").$type<"running" | "done" | "blocked" | "pending" | "failed">().notNull().default("running"),
    estimateUsd: doublePrecision("estimate_usd").notNull().default(0),
    costUsd: doublePrecision("cost_usd").notNull().default(0),
    nodes: jsonb("nodes").$type<Record<string, unknown>>().notNull().default({}),
    made: jsonb("made").$type<string[]>().notNull().default([]),
    startedBy: uuid("started_by").notNull().references(() => members.id),
    createdAt: createdAt(),
    finishedAt: timestamp("finished_at", { withTimezone: true }),
  },
  (t) => [index("flow_runs_flow").on(t.flowId, t.createdAt)],
);

/** What a crew agent proposed on the canvas: shown dashed until the person adds it or drops it. */
export const flowProposals = pgTable(
  "flow_proposals",
  {
    id: id(),
    flowId: uuid("flow_id").notNull().references(() => flows.id, { onDelete: "cascade" }),
    agent: text("agent").notNull(),
    message: text("message").notNull(),
    ops: jsonb("ops").$type<Record<string, unknown>>().notNull(),
    status: text("status").$type<"open" | "accepted" | "dropped">().notNull().default("open"),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    decidedBy: uuid("decided_by").references(() => members.id),
    createdAt: createdAt(),
    decidedAt: timestamp("decided_at", { withTimezone: true }),
  },
  (t) => [index("flow_proposals_flow").on(t.flowId, t.status)],
);

// The Drive (src/lib/drive): folders of a brand space, optionally of one of its campaigns, holding files whose bytes
// are assets; each save or restore is a new version, nothing is overwritten. An imported file is a read-only copy of
// a file of a company drive: an import only ever reads its source.
export const driveImports = pgTable(
  "drive_imports",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    provider: text("provider").$type<DriveProvider>().notNull(),
    name: text("name").notNull(),
    /** Where in the source: a SharePoint site and library, a Google shared drive folder, an S3 bucket and prefix. */
    scope: jsonb("scope").$type<DriveScope>().notNull(),
    /** The read-only credential, sealed by the connectors' vault; never sent back to a browser. */
    credential: jsonb("credential").$type<{ box: string; masterId: string } | null>(),
    status: text("status").$type<"connected" | "needs_sign_in" | "error">().notNull().default("connected"),
    everyHours: integer("every_hours").notNull().default(24),
    lastSyncAt: timestamp("last_sync_at", { withTimezone: true }),
    lastError: text("last_error"),
    /** Set while a pass runs: a second pass of the same import, from "Sync now" or another replica, is refused. */
    runningSince: timestamp("running_since", { withTimezone: true }),
    items: integer("items").notNull().default(0),
    createdBy: text("created_by").notNull(),
    createdAt: createdAt(),
  },
  (t) => [index("drive_imports_space").on(t.spaceId)],
);

export const driveFolders = pgTable(
  "drive_folders",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    parentId: uuid("parent_id"),
    name: text("name").notNull(),
    /** The import that fills it: its files are read-only copies. */
    importId: uuid("import_id").references(() => driveImports.id, { onDelete: "set null" }),
    createdBy: text("created_by").notNull(),
    createdAt: createdAt(),
  },
  (t) => [
    index("drive_folders_space").on(t.spaceId),
    uniqueIndex("drive_folders_name").on(t.spaceId, sql`coalesce(${t.parentId}::text, '')`, t.name),
  ],
);

export const driveFiles = pgTable(
  "drive_files",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    folderId: uuid("folder_id").notNull().references(() => driveFolders.id, { onDelete: "cascade" }),
    name: text("name").notNull(),
    source: text("source").$type<"upload" | "generated" | DriveProvider>().notNull().default("upload"),
    importId: uuid("import_id").references(() => driveImports.id, { onDelete: "set null" }),
    /** The file's id in its source and the tag of the content last copied. */
    externalId: text("external_id"),
    externalTag: text("external_tag"),
    externalPath: text("external_path"),
    readOnly: boolean("read_only").notNull().default(false),
    currentVersion: integer("current_version").notNull().default(1),
    // The lifecycle: a new version is a draft; the agents read the approved version, and none once the file was
    // deleted at its source.
    approvedVersion: integer("approved_version"),
    status: text("status").$type<KnowledgeStatus>().notNull().default("approved"),
    validFrom: timestamp("valid_from", { withTimezone: true }),
    validUntil: timestamp("valid_until", { withTimezone: true }),
    reviewedBy: uuid("reviewed_by").references(() => members.id),
    reviewedAt: timestamp("reviewed_at", { withTimezone: true }),
    removedAt: timestamp("removed_at", { withTimezone: true }),
    createdBy: uuid("created_by").references(() => members.id),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [
    index("drive_files_folder").on(t.folderId, t.updatedAt),
    uniqueIndex("drive_files_external").on(t.importId, t.externalId).where(sql`${t.externalId} is not null`),
  ],
);

export const driveFileVersions = pgTable(
  "drive_file_versions",
  {
    id: id(),
    fileId: uuid("file_id").notNull().references(() => driveFiles.id, { onDelete: "cascade" }),
    version: integer("version").notNull(),
    assetId: uuid("asset_id").notNull().references(() => assets.id),
    note: text("note"),
    /** The version a restore copied. */
    restoredFrom: integer("restored_from"),
    createdBy: uuid("created_by").references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("drive_file_versions_file_version").on(t.fileId, t.version)],
);

// Budgets (the Budgets screen, src/lib/budgets). A budget is a limit on one level and subject per period; the monthly
// caps of connectors and routes stay in connector_settings and connector_routes and are the monthly budgets of the
// connector and agent levels, so a row here for those keeps only their thresholds and their rule at the limit.
export const budgets = pgTable(
  "budgets",
  {
    id: id(),
    level: text("level").$type<BudgetLevel>().notNull(),
    subject: text("subject").notNull(),
    period: text("period").$type<Period>().notNull(),
    limitUsd: doublePrecision("limit_usd").notNull(),
    thresholds: jsonb("thresholds").$type<number[]>().notNull().default([50, 80, 100]),
    atLimit: text("at_limit").$type<AtLimit>().notNull().default("block"),
    updatedBy: text("updated_by").notNull(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [uniqueIndex("budgets_level_subject_period").on(t.level, t.subject, t.period)],
);

/** A request to spend past a budget's limit in one period: filed by a spend the budget holds, or by a person; an
 * approval raises the limit by `amount_usd` until the period ends. One open request per budget and period. */
export const budgetOverruns = pgTable(
  "budget_overruns",
  {
    id: id(),
    level: text("level").$type<BudgetLevel>().notNull(),
    subject: text("subject").notNull(),
    period: text("period").$type<Period>().notNull(),
    periodStart: timestamp("period_start", { withTimezone: true }).notNull(),
    amountUsd: doublePrecision("amount_usd").notNull(),
    reason: text("reason").notNull(),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    requestedBy: text("requested_by").notNull(),
    status: text("status").$type<"open" | "approved" | "declined">().notNull().default("open"),
    decidedBy: text("decided_by"),
    decidedAt: timestamp("decided_at", { withTimezone: true }),
    createdAt: createdAt(),
  },
  (t) => [
    index("budget_overruns_budget").on(t.level, t.subject, t.period, t.periodStart),
    uniqueIndex("budget_overruns_one_open").on(t.level, t.subject, t.period, t.periodStart).where(sql`status = 'open'`),
  ],
);

/** A threshold a budget reached in a period: written once, it is the alert of the Budgets screen and of the thread. */
export const budgetAlerts = pgTable(
  "budget_alerts",
  {
    id: id(),
    level: text("level").$type<BudgetLevel>().notNull(),
    subject: text("subject").notNull(),
    period: text("period").$type<Period>().notNull(),
    periodStart: timestamp("period_start", { withTimezone: true }).notNull(),
    threshold: integer("threshold").notNull(),
    spentUsd: doublePrecision("spent_usd").notNull(),
    limitUsd: doublePrecision("limit_usd").notNull(),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    createdAt: createdAt(),
  },
  (t) => [
    uniqueIndex("budget_alerts_once").on(t.level, t.subject, t.period, t.periodStart, t.threshold),
    index("budget_alerts_created").on(t.createdAt),
  ],
);

/** What each hub run of the crew spent, as the hub's ledger last gave it: the ledger's other half beside
 * connector_calls. */
export const hubRunSpend = pgTable(
  "hub_run_spend",
  {
    project: text("project").notNull(),
    runId: integer("run_id").notNull(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    campaignId: uuid("campaign_id").references(() => campaigns.id, { onDelete: "set null" }),
    agent: text("agent").notNull(),
    title: text("title").notNull(),
    login: text("login"),
    costUsd: doublePrecision("cost_usd").notNull().default(0),
    /** False while a run the composer sent goes on: its cost is read from the hub again until it ends. The crew's
     * runs are kept up to date by the crew itself. */
    settled: boolean("settled").notNull().default(true),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [primaryKey({ columns: [t.project, t.runId] }), index("hub_run_spend_created").on(t.createdAt), index("hub_run_spend_open").on(t.campaignId).where(sql`not ${t.settled}`)],
);

// The crew's skills of a brand space (src/lib/skills). A source is where skills come from: a Git URL pinned to a tag
// or a commit, an uploaded package, or the workspace's own authoring tab. Each skill keeps its versions; Compliance's
// review and the evals' results are stored with the version, and the one that went live is the one the hub has.
export const skillSources = pgTable(
  "skill_sources",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    kind: text("kind").$type<SourceKind>().notNull(),
    label: text("label").notNull(),
    url: text("url"),
    ref: text("ref"),
    commit: text("commit"),
    /** The newest release tag above `ref` the last check found, or null. */
    upstream: jsonb("upstream").$type<{ tag: string; commit: string; checkedAt: string } | null>(),
    createdBy: uuid("created_by").notNull().references(() => members.id),
    createdAt: createdAt(),
  },
  (t) => [index("skill_sources_space").on(t.spaceId)],
);

export const skills = pgTable(
  "skills",
  {
    id: id(),
    spaceId: uuid("space_id").notNull().references(() => spaces.id, { onDelete: "cascade" }),
    sourceId: uuid("source_id").notNull().references(() => skillSources.id, { onDelete: "cascade" }),
    /** The folder of the skill in its source: "" for the top. */
    dir: text("dir").notNull().default(""),
    name: text("name").notNull(),
    description: text("description").notNull(),
    category: text("category").$type<Category>().notNull().default("other"),
    status: text("status").$type<SkillStatus>().notNull().default("in_review"),
    liveVersionId: uuid("live_version_id"),
    agents: jsonb("agents").$type<CrewRole[]>().notNull().default([]),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [uniqueIndex("skills_space_name").on(t.spaceId, sql`lower(${t.name})`), index("skills_source").on(t.sourceId)],
);

export const skillVersions = pgTable(
  "skill_versions",
  {
    id: id(),
    skillId: uuid("skill_id").notNull().references(() => skills.id, { onDelete: "cascade" }),
    version: text("version"),
    origin: text("origin").$type<VersionOrigin>().notNull(),
    status: text("status").$type<VersionStatus>().notNull(),
    ref: text("ref"),
    commit: text("commit"),
    /** The files as the source gave them. */
    files: jsonb("files").$type<SkillFile[]>().notNull(),
    /** The files after Compliance's review: what the evals run and the hub gets. */
    reviewed: jsonb("reviewed").$type<SkillFile[] | null>(),
    compliance: jsonb("compliance").$type<Omit<ComplianceResult, "files"> | null>(),
    evals: jsonb("evals").$type<EvalRun | null>(),
    trial: jsonb("trial").$type<{ taskId: string | null; state: string; brief: string; agent: CrewRole; output: string | null; error: string | null } | null>(),
    hub: jsonb("hub").$type<{ version: number; sha256: string } | null>(),
    note: text("note"),
    authorId: uuid("author_id").references(() => members.id),
    diffReviewedBy: uuid("diff_reviewed_by").references(() => members.id),
    diffReviewedAt: timestamp("diff_reviewed_at", { withTimezone: true }),
    approvedBy: uuid("approved_by").references(() => members.id),
    approvedAt: timestamp("approved_at", { withTimezone: true }),
    createdAt: createdAt(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [index("skill_versions_skill").on(t.skillId, t.createdAt)],
);

/** A pilot: the brand spaces it measures, its dates, the baseline of the old process and the target of each measure.
 * The figures are not kept: the Pilot screen reads them from the campaigns, the ledger and the sign-offs. */
export const pilots = pgTable("pilots", {
  id: id(),
  name: text("name").notNull(),
  spaceIds: jsonb("space_ids").$type<string[]>().notNull().default([]),
  startsOn: timestamp("starts_on", { withTimezone: true }).notNull(),
  endsOn: timestamp("ends_on", { withTimezone: true }).notNull(),
  baseline: jsonb("baseline").$type<PilotBaseline>().notNull(),
  targets: jsonb("targets").$type<PilotTargets>().notNull().default({}),
  updatedBy: text("updated_by").notNull(),
  createdAt: createdAt(),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

/** The score (1 to 5) a signer gave the sign-off they just made: one per signature. */
export const signoffRatings = pgTable(
  "signoff_ratings",
  {
    id: id(),
    campaignId: uuid("campaign_id").notNull().references(() => campaigns.id, { onDelete: "cascade" }),
    round: integer("round").notNull(),
    tier: text("tier").notNull(),
    actorId: uuid("actor_id").notNull().references(() => members.id),
    score: integer("score").notNull(),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex("signoff_ratings_signature").on(t.campaignId, t.round, t.tier), index("signoff_ratings_created").on(t.createdAt)],
);

/** What the organization's MCP server offers outside assistants: the tools an admin turned on and the highest data
 * level their answers may carry. No row: every tool, at most internal. */
export const mcpSettings = pgTable("mcp_settings", {
  id: integer("id").primaryKey().default(1),
  tools: jsonb("tools").$type<string[]>().notNull(),
  maxLevel: text("max_level").notNull().default("internal"),
  updatedBy: text("updated_by"),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});

/** An OAuth client an assistant registered for itself (RFC 7591): public, PKCE only, no secret. */
export const mcpClients = pgTable("mcp_clients", {
  clientId: text("client_id").primaryKey(),
  name: text("name").notNull(),
  redirectUris: jsonb("redirect_uris").$type<string[]>().notNull(),
  createdAt: createdAt(),
});

/** An authorization code, by its hash: used once, within minutes, with the PKCE verifier of its challenge. */
export const mcpCodes = pgTable("mcp_codes", {
  codeHash: text("code_hash").primaryKey(),
  clientId: text("client_id").notNull().references(() => mcpClients.clientId, { onDelete: "cascade" }),
  memberId: uuid("member_id").notNull().references(() => members.id, { onDelete: "cascade" }),
  redirectUri: text("redirect_uri").notNull(),
  codeChallenge: text("code_challenge").notNull(),
  resource: text("resource").notNull(),
  expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
});

/** A person's connection of one assistant: its tokens by their hashes, and the hub session the knowledge tool reads
 * the graph with, sealed under the organization's key. A revoked connection answers no call after. */
export const mcpConnections = pgTable(
  "mcp_connections",
  {
    id: id(),
    clientId: text("client_id").notNull().references(() => mcpClients.clientId, { onDelete: "cascade" }),
    memberId: uuid("member_id").notNull().references(() => members.id, { onDelete: "cascade" }),
    resource: text("resource").notNull(),
    accessHash: text("access_hash").notNull().unique(),
    accessExpiresAt: timestamp("access_expires_at", { withTimezone: true }).notNull(),
    refreshHash: text("refresh_hash").notNull().unique(),
    refreshExpiresAt: timestamp("refresh_expires_at", { withTimezone: true }).notNull(),
    hubSealed: text("hub_sealed"),
    hubLogin: text("hub_login"),
    hubExpiresAt: timestamp("hub_expires_at", { withTimezone: true }),
    lastUsedAt: timestamp("last_used_at", { withTimezone: true }),
    revokedAt: timestamp("revoked_at", { withTimezone: true }),
    revokedBy: text("revoked_by"),
    createdAt: createdAt(),
  },
  (t) => [index("mcp_connections_member").on(t.memberId)],
);
