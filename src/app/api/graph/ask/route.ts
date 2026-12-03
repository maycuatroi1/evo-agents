import { randomUUID } from "node:crypto";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { SSE_HEADERS } from "@/lib/agui/sse";
import { hubAs } from "@/lib/hub-as";
import { serverPrefs } from "@/lib/i18n/server";
import { askStream } from "@/lib/kg/ask";
import { kgClient } from "@/lib/kg/client";
import { graphContext } from "@/lib/kg/context";
import { sameOrigin } from "@/lib/same-origin";
import { currentSession } from "@/lib/session";
import { aiClosed } from "@/lib/tenant/approval";

const AskInput = z.object({
  question: z.string().trim().max(500).default(""),
  focus: z.string().max(220).optional(),
  project: z.string().max(100).optional(),
});

/** Ask the Graph agent: an AG-UI run over SSE, read from the graph with the person's own hub session. */
export async function POST(req: Request) {
  const closed = await aiClosed();
  if (closed) return closed;
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  if (!sameOrigin(req)) return NextResponse.json({ error: "cross-origin write refused" }, { status: 403 });
  const parsed = AskInput.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "bad request" }, { status: 400 });
  const { question, focus, project: wanted } = parsed.data;
  if (!question && !focus) return NextResponse.json({ error: "ask a question or name a node" }, { status: 400 });
  const ctx = await graphContext(db(), session.login, wanted);
  if (!ctx.project) return NextResponse.json({ error: "none of your brand spaces has a hub project" }, { status: 409 });
  const { t } = await serverPrefs();
  const stream = askStream({
    client: kgClient({ hub: hubAs(session.token), project: ctx.project, login: session.login }),
    index: ctx.index,
    question,
    focus,
    t,
    spaceNames: new Map(ctx.shown.map((s) => [s.slug, s.name])),
    runId: randomUUID(),
    // The Curator of the project's first space writes the answer from the kg results; the rule reader when it cannot.
    model: { hub: hubAs(session.token), project: ctx.project, spaceSlug: ctx.shown[0]?.slug ?? "" },
  });
  return new Response(stream, { headers: SSE_HEADERS });
}
