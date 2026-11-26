import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { CONNECTORS, CONNECTOR_IDS } from "@/lib/ai/catalog";
import { config } from "@/lib/config";
import { STEP_KEYS, gateOf } from "@/lib/create/flow";
import { angleTotal } from "@/lib/create/store";
import { dispatchInspected, type HubCall } from "@/lib/dlp";
import { guardCampaign } from "@/lib/guard";
import { HubError, hubFetch } from "@/lib/hub";
import { bucket } from "@/lib/dam/bucket";
import { memberIdOf } from "@/lib/connectors/http-api";
import { serviceDeps } from "@/lib/connectors/jobs";
import { governedCall } from "@/lib/connectors/service";

const Body = z.object({
  step: z.enum(STEP_KEYS),
  target: z.union([z.literal("hub"), z.enum(CONNECTOR_IDS)]),
  text: z.string().trim().min(1).max(16_000),
});

// The composer's send: the hub's DLP policy sees the text first, and only the text it clears leaves, to a hub task
// run under the caller's own principal or to a media connector. A connector call is a governed one (approvals, the
// space's switch, caps, sandbox without a key), its output an asset of the space. A block answers 422 with the
// findings, never a value.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { step, target, text } = parsed.data;
  const { campaign, session } = guard;
  const gate = gateOf(step, await angleTotal(db(), campaign.id));
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  if (!campaign.hubProject) {
    return NextResponse.json({ error: "this space has no hub project, so nothing can be inspected or sent" }, { status: 409 });
  }
  const project = campaign.hubProject;
  const hub: HubCall = (path, init) => hubFetch(config().hubUrl, session.token, path, init);
  if (target !== "hub") return viaConnector(hub, target, text, { ...campaign, login: session.login });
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
  try {
    const out = await dispatchInspected(hub, project, text, send);
    if (out.status === "blocked") {
      return NextResponse.json({ error: "blocked by the DLP policy", inspection: out.inspection }, { status: 422 });
    }
    return NextResponse.json(out);
  } catch (e) {
    const status = e instanceof HubError ? e.status : 0;
    const message = e instanceof Error ? e.message : "dispatch failed";
    return NextResponse.json({ error: message, hub_status: status || undefined }, { status: 502 });
  }
}

async function viaConnector(hub: HubCall, target: string, text: string, campaign: { id: string; spaceId: string; hubProject: string | null; login: string }) {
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
