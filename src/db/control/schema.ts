import { sql } from "drizzle-orm";
import { pgEnum, pgTable, text, timestamp, uniqueIndex, uuid } from "drizzle-orm/pg-core";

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
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [uniqueIndex("orgs_slug_key").on(t.slug)],
);
