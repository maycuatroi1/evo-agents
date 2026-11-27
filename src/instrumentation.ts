// Next.js runs this once per server process: it starts the worker that follows the connectors' long jobs (video,
// long voice) and the one that follows running crews nobody watches (crew/driver.ts). The import sits inside the
// NEXT_RUNTIME check so the edge compile drops it; an early return does not, and pulled pg (and fs) into the edge
// bundle in `next dev`.
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { registerNode } = await import("./instrumentation-node");
    registerNode();
  }
}
