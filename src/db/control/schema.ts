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
    /** The organization's database. */
    databaseUrl: text("database_url").notNull(),
    /** The organization's media bucket. */
    bucket: text("bucket").notNull(),
    /** The organization's hub app. */
    hubApp: text("hub_app").notNull(),
    /** The organization's hub project, once made. */
    hubProject: text("hub_project"),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (t) => [uniqueIndex("orgs_slug_key").on(t.slug)],
);
