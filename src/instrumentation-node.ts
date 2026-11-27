import { db } from "./db/client";
import { bucket } from "./lib/dam/bucket";
import { startWorker } from "./lib/connectors/jobs";

// Node-only half of instrumentation.ts: kept in its own module so the edge build never bundles pg.
export function registerNode() {
  if (process.env.CONNECTOR_WORKER === "off") return;
  startWorker(db, bucket);
}
