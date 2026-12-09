import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { CONNECTORS, CONNECTOR_IDS } from "@/lib/ai/catalog";
import { config } from "@/lib/config";
import { FORMAT_KEYS, STEP_KEYS, aspectOf, gateOf, type FormatKey } from "@/lib/create/flow";
import { angleState } from "@/lib/create/store";
import { dispatchInspected, type HubCall } from "@/lib/dlp";
import { guardCampaign } from "@/lib/guard";
import { HubError, hubFetch } from "@/lib/hub";
import { bucket } from "@/lib/dam/bucket";
import { memberIdOf } from "@/lib/connectors/http-api";
import { emitInto, serviceDeps } from "@/lib/connectors/jobs";
import { HUB_CONNECTOR } from "@/lib/budgets/model";
import { pgBudgetGate, recordSentRun, settleHubRuns } from "@/lib/budgets/store";
import { governedCall } from "@/lib/connectors/service";
import { deskStoreFor } from "@/lib/thread/campaign";
import { blockedEvents, displayName, recordSafely, sentEvents } from "@/lib/thread/record";
import { refuseWithout } from "@/lib/access/guard";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({
  step: z.enum(STEP_KEYS),
  target: z.union([z.literal("hub"), z.enum(CONNECTOR_IDS)]),
  text: z.string().trim().min(1).max(16_000),
  /** The deliverable the prompt is for, which names its agent when the text calls none with @. */
  format: z.enum(FORMAT_KEYS).optional(),
});

// The composer's send: the hub's DLP policy sees the text first, and only the text it clears leaves, to a hub task
// run under the caller's own principal or to a media connector. A connector call is a governed one (approvals, the
// space's switch, caps, sandbox without a key), its output an asset of the space. A block answers 422 with the
// findings, never a value. The campaign thread gets the masked text as the person's message and the send's record:
// who approved it, to which connector, for which agent, which is the provenance of the version it makes (`ref`).
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "connector", `${guard.campaign.title}: send`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { step, target, text, format } = parsed.data;
  const { campaign, session } = guard;
  const angle = await angleState(db(), campaign.id);
  const gate = gateOf(step, angle.total, angle.approved);
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  if (!campaign.hubProject) {
    return NextResponse.json({ error: "this space has no hub project, so nothing can be inspected or sent" }, { status: 409 });
  }
  const project = campaign.hubProject;
  const hub: HubCall = (path, init) => hubFetch(config().hubUrl, session.token, path, init);
  if (target !== "hub") return viaConnector(hub, target, text, { ...campaign, login: session.login }, format);
  // A hub task run spends on the hub: the budgets that count the hub's runs answer before it is sent, with what the
  // campaign's earlier sends spent read from the hub first.
  await settleHubRuns(db(), hub, campaign.id).catch(() => undefined);
  const budget = await pgBudgetGate(db(), emitInto(db())).check(
    { spaceId: campaign.spaceId, campaignId: campaign.id, login: session.login, connector: HUB_CONNECTOR, agent: null },
    0,
  );
  if (!budget.ok) return NextResponse.json({ error: budget.message, budget: { action: budget.action, requestId: budget.requestId } }, { status: 409 });
  const send = async (cleared: string) => {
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
  };
  const store = deskStoreFor(db(), campaign, session.token);
  try {
    const out = await dispatchInspected(hub, project, text, send);
    const by = await displayName(db(), session.login);
    if (out.status === "blocked") {
      await recordSafely(store, (cur) => blockedEvents(cur, step, target, out.inspection, by));
      return NextResponse.json({ error: "blocked by the DLP policy", inspection: out.inspection }, { status: 422 });
    }
    const task = out.result.kind === "task" ? (out.result.task as { task_id?: unknown; run_id?: unknown }) : null;
    const run = typeof task?.task_id === "number" ? task.task_id : null;
    // The run is booked in the budgets' ledger at once; what it spends is read from the hub on the next sends.
    if (typeof task?.run_id === "number") {
      await recordSentRun(db(), { project, runId: task.run_id, spaceId: campaign.spaceId, campaignId: campaign.id, title: `Creative desk: ${step}`, login: session.login }).catch(() => undefined);
    }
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

async function viaConnector(
  hub: HubCall,
  target: string,
  text: string,
  campaign: { id: string; spaceId: string; hubProject: string | null; login: string },
  format?: FormatKey,
) {
  const c = CONNECTORS.find((x) => x.id === target)!;
  const d = db();
  const memberId = await memberIdOf(d, campaign.login);
  if (!memberId) return NextResponse.json({ error: "no member" }, { status: 409 });
  try {
    const out = await governedCall(serviceDeps(d, bucket, hub), {
      target: { connector: c.id, model: c.model },
      spaceId: campaign.spaceId,
      hubProject: campaign.hubProject,
      campaignId: campaign.id,
      prompt: text,
      level: "internal",
      // The deliverable's shape: a KV is 16:9, a social post 4:5, a storyboard 9:16 (each model takes its nearest).
      request: aspectOf(format) ? { aspectRatio: aspectOf(format) } : undefined,
      login: campaign.login,
      memberId,
    });
    if (out.status === "blocked") {
      return NextResponse.json({ error: "blocked by the DLP policy", inspection: out.inspection }, { status: 422 });
    }
    if (out.status === "refused") return NextResponse.json({ error: out.message, skipped: out.skipped }, { status: 409 });
    const generation = { connector: c.id, capability: c.capability, mode: out.mode, text: out.text ?? "", url: out.url, status: out.status, jobId: out.jobId, assetIds: out.assetIds };
    return NextResponse.json({ status: "sent", inspection: out.inspection, result: { kind: "generation", generation } });
  } catch (e) {
    const status = e instanceof HubError ? e.status : 0;
    const message = e instanceof Error ? e.message : "dispatch failed";
    return NextResponse.json({ error: message, hub_status: status || undefined }, { status: 502 });
  }
}
