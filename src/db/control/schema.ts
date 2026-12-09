import { sql } from "drizzle-orm";
import { boolean, doublePrecision, integer, pgEnum, pgTable, text, timestamp, uniqueIndex, uuid } from "drizzle-orm/pg-core";

// The control plane: the platform's own database, apart from every organization's. It holds the directory of
// organizations (where each one's data lives and what it is on the hub) and no business data of any of them; the
// 51 tables of drizzle/ live in each organization's database. Its migrations are under drizzle-control/.

export const orgStatus = pgEnum("org_status", ["pending_verification", "pending_approval", "active", "suspended"]);

export const orgs = pgTable(
  "orgs",
  {
    id: uuid("id").primaryKey().defaultRandom(),
    /** The subdomain: <slug>.<root domain>, under the hub's rule for app names. */
    slug: text("slug").notNull(),
    name: text("name").notNull(),
    status: orgStatus("status").notNull().default("pending_verification"),
    /** The organization's media bucket. */
    bucket: text("bucket").notNull(),
    /** The organization's hub app. */
    hubApp: text("hub_app").notNull(),
    /** The organization's hub project, once made. */
    hubProject: text("hub_project"),
    /** The organization's data key, wrapped under the platform's master key (src/lib/tenant/keys.ts). Every sealed_
     * column below is sealed under it. */
    dataKey: text("data_key"),
    /** The organization's database URL, its role's password in it. */
    sealedDatabaseUrl: text("sealed_database_url"),
    /** The access key whose policy reaches the organization's bucket alone, and its secret key, sealed. */
    bucketAccessKey: text("bucket_access_key"),
    sealedBucketSecretKey: text("sealed_bucket_secret_key"),
    /** The hub app's secret and the webhook secret of the organization's hub project. */
    sealedHubAppSecret: text("sealed_hub_app_secret"),
    sealedWebhookSecret: text("sealed_webhook_secret"),
    /** The provisioning steps done (src/lib/tenant/provision.ts), so a run after a failure finishes the rest. */
    provisioned: text("provisioned").array().notNull().default(sql`'{}'::text[]`),
    /** Whether the organization's connectors without a key of their own call with the platform's keys, and the USD a
     * month those calls may spend. */
    platformKeysOn: boolean("platform_keys_on").notNull().default(true),
    platformCapUsd: doublePrecision("platform_cap_usd").notNull().default(50),
    /** When the platform approved the organization (its AI turned on), and when it suspended it. */
    approvedAt: timestamp("approved_at", { withTimezone: true }),
    suspendedAt: timestamp("suspended_at", { withTimezone: true }),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [uniqueIndex("orgs_slug_key").on(t.slug)],
);

/** A sign-up waiting for its address to be verified (src/lib/platform/signup.ts): the organization it holds, in status
 * pending_verification, and the person who will be its first admin. Their password is kept hashed, never in plain,
 * and the link's token only as its SHA-256. The row goes once the organization is made; it is the only thing about a
 * person the control plane holds, and only until then. */
export const orgSignups = pgTable("org_signups", {
  orgId: uuid("org_id")
    .primaryKey()
    .references(() => orgs.id, { onDelete: "cascade" }),
  email: text("email").notNull(),
  adminName: text("admin_name").notNull(),
  passwordHash: text("password_hash").notNull(),
  tokenHash: text("token_hash").notNull().unique(),
  expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
  createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
});

/** The platform's admins, who approve and suspend organizations on the console at the root domain. Made only with
 * `pnpm platform:admin`, never by signing up; each signs in with email, password and TOTP. The TOTP secret is sealed
 * under the platform's master key. */
export const platformAdmins = pgTable(
  "platform_admins",
  {
    id: uuid("id").primaryKey().defaultRandom(),
    email: text("email").notNull(),
    passwordHash: text("password_hash").notNull(),
    sealedTotpSecret: text("sealed_totp_secret").notNull(),
    /** The last TOTP time step used, so a code is good once. */
    lastTotpStep: integer("last_totp_step").notNull().default(0),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [uniqueIndex("platform_admins_email_key").on(t.email)],
);

/** A platform admin's signed-in session on the console: the cookie holds the token, this row only its SHA-256. */
export const platformSessions = pgTable("platform_sessions", {
  tokenHash: text("token_hash").primaryKey(),
  adminId: uuid("admin_id")
    .notNull()
    .references(() => platformAdmins.id, { onDelete: "cascade" }),
  expiresAt: timestamp("expires_at", { withTimezone: true }).notNull(),
  createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
});

/** Fixed-window counters of the root domain's rate limits (sign-up by IP and by address, the console's sign-in). */
export const platformRateLimits = pgTable("platform_rate_limits", {
  key: text("key").primaryKey(),
  count: integer("count").notNull(),
  windowStart: timestamp("window_start", { withTimezone: true }).notNull(),
});

/** The platform's own keys to the model providers (src/lib/platform/keys.ts), one per provider, sealed under the
 * platform's master key with the provider as additional data. Who added it stands for the platform's IT and Legal
 * approval, which the connectors that use it carry. */
export const platformKeys = pgTable("platform_keys", {
  provider: text("provider").primaryKey(),
  sealedKey: text("sealed_key").notNull(),
  approvedBy: text("approved_by").notNull(),
  addedAt: timestamp("added_at", { withTimezone: true }).notNull().defaultNow(),
  rotatedAt: timestamp("rotated_at", { withTimezone: true }),
});
