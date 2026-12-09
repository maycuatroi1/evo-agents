import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { spaceBySlug } from "@/lib/create/spaces";
import { bucket } from "@/lib/dam/bucket";
import { callAnswer, failure, hubAs, memberIdOf } from "@/lib/connectors/http-api";
import { hubModels } from "@/lib/connectors/hub-models";
import { serviceDeps } from "@/lib/connectors/jobs";
import { languageTestResult, startLanguageTest } from "@/lib/connectors/language-test";
import { guardAdmin } from "@/lib/connectors/overview";
import { connectorById } from "@/lib/connectors/registry";
import { governedCall } from "@/lib/connectors/service";
import { refuseWithout } from "@/lib/access/guard";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({ space: z.string().min(1).max(80), model: z.string().min(1).max(120), prompt: z.string().trim().min(1).max(4000) });

// An admin's test call: the same gate and DLP inspection as an agent's, on the connector alone (no fallback). A
// language model runs as a task run of the space's hub project, on a model the project may run.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "connector", `${(await ctx.params).id}: test`);
  if (refused) return refused;
  const id = (await ctx.params).id;
  const c = connectorById(id);
  if (!c) return NextResponse.json({ error: "no such connector" }, { status: 404 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || (c.route === "adapter" && !c.models.some((m) => m.id === parsed.data.model))) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const space = await spaceBySlug(d, parsed.data.space);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  const memberId = await memberIdOf(d, guard.session.login);
  if (!memberId) return NextResponse.json({ error: "sign in to the workspace once before testing" }, { status: 409 });
  const hub = hubAs(guard.session.token);
  const target = { connector: id, model: parsed.data.model };
  try {
    if (c.route === "hub") {
      const project = space.hubProject;
      if (!project) return NextResponse.json({ error: "this space has no hub project" }, { status: 409 });
      const runnable = (await hubModels(hub, project)).languages.find((l) => l.connector === id)?.models ?? [];
      if (!runnable.includes(parsed.data.model)) return NextResponse.json({ error: `the hub runs no ${parsed.data.model} for this space` }, { status: 409 });
      const out = await governedCall(serviceDeps(d, bucket, hub), {
        target,
        spaceId: space.id,
        hubProject: project,
        prompt: parsed.data.prompt,
        level: "internal",
        login: guard.session.login,
        memberId,
        ask: (cleared) => startLanguageTest(hub, project, parsed.data.model, cleared),
      });
      return callAnswer(out);
    }
    const out = await governedCall(serviceDeps(d, bucket, hub), {
      target,
      spaceId: space.id,
      hubProject: space.hubProject,
      prompt: parsed.data.prompt,
      level: "internal",
      login: guard.session.login,
      memberId,
    });
    return callAnswer(out);
  } catch (e) {
    return failure(e);
  }
}

// The answer of a language model's test run, by its task id.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const url = new URL(req.url);
  const task = url.searchParams.get("task") ?? "";
  const slug = url.searchParams.get("space") ?? "";
  if (connectorById((await ctx.params).id)?.route !== "hub" || !/^[0-9A-Za-z_-]{1,64}$/.test(task)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const space = await spaceBySlug(db(), slug);
  if (!space?.hubProject) return NextResponse.json({ error: "no such space" }, { status: 404 });
  try {
    return NextResponse.json(await languageTestResult(hubAs(guard.session.token), space.hubProject, task));
  } catch (e) {
    return failure(e);
  }
}
