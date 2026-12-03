import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { controlDb } from "@/db/control/client";
import { makeS3 } from "../dam/s3";
import { masterKeysFrom } from "./keys";
import { minioAdmin } from "./minio";
import { pgAdmin, type ProvisionDeps } from "./provision";

// Provisioning's dependencies from the environment: the control plane (CONTROL_DATABASE_URL), the master key
// (PLATFORM_MASTER_KEY), the provisioning role (PROVISION_DATABASE_URL) and the bucket service with the platform's
// keys (S3_ENDPOINT, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY), which must be a MinIO admin.

/** Apply the workspace's migrations (drizzle/, under the working directory) to one database, on a connection of its
 * own, as the role in its URL. */
export async function migrateDatabase(url: string, folder = "drizzle"): Promise<void> {
  const pool = new Pool({ connectionString: url, max: 1 });
  try {
    await migrate(drizzle(pool), { migrationsFolder: folder });
  } finally {
    await pool.end();
  }
}

export function provisionDeps(env: Record<string, string | undefined> = process.env): ProvisionDeps {
  const need = (name: string) => {
    const v = env[name];
    if (!v) throw new Error(`missing environment variable ${name}`);
    return v;
  };
  const access = {
    endpoint: need("S3_ENDPOINT"),
    region: env.S3_REGION || "us-east-1",
    accessKeyId: need("S3_ACCESS_KEY_ID"),
    secretAccessKey: need("S3_SECRET_ACCESS_KEY"),
  };
  return {
    control: controlDb(need("CONTROL_DATABASE_URL")),
    master: masterKeysFrom(env),
    pg: pgAdmin(need("PROVISION_DATABASE_URL")),
    storage: minioAdmin(access, makeS3(access)),
    migrate: (url) => migrateDatabase(url),
  };
}
