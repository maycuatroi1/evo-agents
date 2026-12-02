import { db } from "./db/client";
import { bucket } from "./lib/dam/bucket";
import { startWorker } from "./lib/connectors/jobs";
import { startCrewDriver } from "./lib/crew/driver";
import { currentVault } from "./lib/connectors/vault";
import { startImportWorker } from "./lib/drive/store";
import { eachServedOrg } from "./lib/tenant/each";

// Node-only half of instrumentation.ts: kept in its own module so the edge build never bundles pg.
// Each worker goes over the organizations the control plane serves, one at a time, in each one's context.
// CONNECTOR_WORKER=off, CREW_DRIVER=off and DRIVE_IMPORTS=off leave each worker to another replica.
export function registerNode() {
  const each = eachServedOrg();
  if (process.env.CONNECTOR_WORKER !== "off") startWorker(db, bucket, each);
  if (process.env.CREW_DRIVER !== "off") startCrewDriver(db, each);
  if (process.env.DRIVE_IMPORTS !== "off") startImportWorker(db, { bucket, vault: currentVault }, each);
}
