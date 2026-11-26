import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { connector, CONNECTOR_IDS } from "@/lib/ai/connectors";
import { config } from "@/lib/config";
import { FORMAT_KEYS, STEP_KEYS, gateOf } from "@/lib/create/flow";
import { angleTotal } from "@/lib/create/store";
import { dispatchInspected, type HubCall } from "@/lib/dlp";
import { guardCampaign } from "@/lib/guard";
import { HubError, hubFetch } from "@/lib/hub";
import { deskStoreFor } from "@/lib/thread/campaign";
import { blockedEvents, displayName, recordSafely, sentEvents } from "@/lib/thread/record";

const Body = z.object({
  step: z.enum(STEP_KEYS),
  target: z.union([z.literal("hub"), z.enum(CONNECTOR_IDS)]),
  text: z.string().trim().min(1).max(16_000),
  /** The deliverable the prompt is for, which names its agent when the text calls none with @. */
  format: z.enum(FORMAT_KEYS).optional(),
});

// The composer's send: the hub's DLP policy sees the text first, and only the text it clears leaves, to a hub task
// run under the caller's own principal or to an AI connector. A block answers 422 with the findings, never a value.
// The campaign thread gets the masked text as the person's message and the send's record: who approved it, to
// which connector, for which agent, which is the provenance of the version it makes (`ref`).
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { step, target, text, format } = parsed.data;
  const { campaign, session } = guard;
  const gate = gateOf(step, await angleTotal(db(), campaign.id));
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  if (!campaign.hubProject) {
    return NextResponse.json({ error: "this space has no hub project, so nothing can be inspected or sent" }, { status: 409 });
  }
  const project = campaign.hubProject;
  const hub: HubCall = (path, init) => hubFetch(config().hubUrl, session.token, path, init);
  const send = async (cleared: string) => {
    if (target === "hub") {
      const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task: cleared,
          // A fixed title: only the inspected text and ids leave, never the campaign title.
          title: `Creative desk: ${step}`,
          input: { campaign: campaign.id, sop: campaign.sop, step },
        }),
      });
      if (!res.ok) throw new HubError(res.status, `the hub refused the task run (${res.status})`);
      return { kind: "task" as const, task: await res.json() };
    }
    return { kind: "generation" as const, generation: await connector(target)!.generate(cleared) };
  };
  const store = deskStoreFor(db(), campaign, session.token);
  try {
    const out = await dispatchInspected(hub, project, text, send);
    const by = await displayName(db(), session.login);
    if (out.status === "blocked") {
      await recordSafely(store, (cur) => blockedEvents(cur, step, target, out.inspection, by));
      return NextResponse.json({ error: "blocked by the DLP policy", inspection: out.inspection }, { status: 422 });
    }
    const task = out.result.kind === "task" ? (out.result.task as { task_id?: unknown }) : null;
    const run = typeof task?.task_id === "number" ? task.task_id : null;
    let ref: string | null = null;
    await recordSafely(store, (cur, desk) => {
      const sent = sentEvents(cur, desk, { step, target, text, inspection: out.inspection, by, run, format });
      ref = sent.record.ref;
      return sent.events;
    });
    return NextResponse.json({ ...out, ref });
  } catch (e) {
    const status = e instanceof HubError ? e.status : 0;
    const message = e instanceof Error ? e.message : "dispatch failed";
    return NextResponse.json({ error: message, hub_status: status || undefined }, { status: 502 });
  }
}
