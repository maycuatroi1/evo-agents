import { NextResponse } from "next/server";
import { probeAll } from "@/lib/health";

export const dynamic = "force-dynamic";

// Liveness with ?live (the process answers), readiness without: 503 when the database is down, since nothing works
// without it; the hub, the bucket and the render service are reported, as booleans only.
export async function GET(req: Request) {
  if (new URL(req.url).searchParams.has("live")) return NextResponse.json({ ok: true });
  const probes = await probeAll();
  const up = Object.fromEntries(probes.map((p) => [p.name, p.ok]));
  return NextResponse.json({ ok: probes.every((p) => p.ok), ...up }, { status: up.database ? 200 : 503 });
}
