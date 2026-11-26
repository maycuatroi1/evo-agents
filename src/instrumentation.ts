// Next.js runs this once per server process: it starts the worker that follows the connectors' long jobs (video,
// long voice). CONNECTOR_WORKER=off leaves it to another replica.
export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs" || process.env.CONNECTOR_WORKER === "off") return;
  const [{ db }, { bucket }, { startWorker }] = await Promise.all([import("./db/client"), import("./lib/dam/bucket"), import("./lib/connectors/jobs")]);
  startWorker(db, bucket);
}
