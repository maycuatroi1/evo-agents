import { defineConfig } from "drizzle-kit";

// The control plane's schema and migrations, apart from the organizations' (drizzle.config.ts and drizzle/).
export default defineConfig({
  schema: "./src/db/control/schema.ts",
  out: "./drizzle-control",
  dialect: "postgresql",
  dbCredentials: { url: process.env.CONTROL_DATABASE_URL ?? "postgresql://localhost:5432/control" },
});
