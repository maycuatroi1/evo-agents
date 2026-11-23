import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { campaignFacts } from "@/lib/dashboard/store";
import { dlpBlocks, executiveMetrics, slaReadiness, teamPerformance, type DlpCount } from "@/lib/dashboard/metrics";
import { guardSpaceRow } from "@/lib/guard";
import { probeAll } from "@/lib/health";
import { hubAs } from "@/lib/hub-as";
import { teamsOf } from "@/lib/pop/store";

// The executive dashboard of a space: the four metrics against the first week, each team, readiness, and the hub's
// DLP counts of the space's project (null when the hub does not answer them).
export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "team_lead");
  if (!guard.ok) return guard.response;
  const { space, session } = guard;
  const d = db();
  const [facts, teams, probes] = await Promise.all([campaignFacts(d, space.id), teamsOf(d, space.id), probeAll()]);
  let dlp: ReturnType<typeof dlpBlocks> | null = null;
  if (space.hubProject) {
    const res = await hubAs(session.token)(`/v1/projects/${encodeURIComponent(space.hubProject)}/dlp-policy`, { method: "GET" }).catch(() => null);
    if (res?.ok) dlp = dlpBlocks(((await res.json()) as { counts?: DlpCount[] }).counts ?? []);
  }
  const costs = space.outsourceCosts;
  return NextResponse.json({
    metrics: executiveMetrics(facts, new Date(), costs.perFormat),
    currency: costs.currency || null,
    teams: teamPerformance(
      facts.map((f) => ({ ...f, team: f.team ? (teams.find((t) => t.slug === f.team)?.name ?? f.team) : null })),
      teams.map((t) => t.name),
    ),
    sla: slaReadiness(probes),
    dlp,
    campaigns: facts.length,
  });
}
