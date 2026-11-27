import { db } from "./db/client";
import { bucket } from "./lib/dam/bucket";
import { startWorker } from "./lib/connectors/jobs";
import { startCrewDriver } from "./lib/crew/driver";
import { vaultFrom } from "./lib/connectors/vault";
import { startImportWorker } from "./lib/drive/store";

// Node-only half of instrumentation.ts: kept in its own module so the edge build never bundles pg.
// CONNECTOR_WORKER=off, CREW_DRIVER=off and DRIVE_IMPORTS=off leave each worker to another replica.
export function registerNode() {
  if (process.env.CONNECTOR_WORKER !== "off") startWorker(db, bucket);
  if (process.env.CREW_DRIVER !== "off") startCrewDriver(db);
  if (process.env.DRIVE_IMPORTS !== "off") startImportWorker(db, { bucket, vault: vaultFrom() });
}
