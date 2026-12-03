import { db } from "@/db/client";
import { notifier } from "@/lib/agui/notify";
import { ensureRelay } from "@/lib/deliveries";
import { forSpace, orgBus } from "@/lib/events";
import { guardSpaceRow } from "@/lib/guard";
import { currentOrg } from "@/lib/tenant/request";

export const dynamic = "force-dynamic";

// The hub's webhook events of a space's project, as Server-Sent Events: a page refreshes on a run, a task result or
// a Curator proposal of its own space and hears nothing of another's.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const project = guard.space.hubProject;
  // This replica hears every delivery, whichever replica the hub's webhook reached.
  const org = await currentOrg();
  const bus = orgBus(org.slug);
  await ensureRelay(org.slug, db(), notifier(org), bus).catch(() => {});
  const enc = new TextEncoder();
  let stop = () => {};
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const send = (chunk: string) => {
        try {
          controller.enqueue(enc.encode(chunk));
        } catch {
          stop();
        }
      };
      const unsubscribe = bus.subscribe((e) => {
        const out = forSpace(e, project);
        if (out) send(`id: ${out.id}\nevent: ${out.event}\ndata: ${JSON.stringify(out)}\n\n`);
      });
      const ping = setInterval(() => send(": ping\n\n"), 25_000);
      stop = () => {
        clearInterval(ping);
        unsubscribe();
      };
      req.signal.addEventListener("abort", () => {
        stop();
        try {
          controller.close();
        } catch {
          // already closed by the client
        }
      });
      send(": open\n\n");
    },
    cancel() {
      stop();
    },
  });
  return new Response(body, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no" },
  });
}
