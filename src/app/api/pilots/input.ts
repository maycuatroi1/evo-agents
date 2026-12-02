import { cleanBaseline, cleanTargets, PilotError, type PilotInput } from "@/lib/pilot/store";

/** A pilot as a request body gives it; a PilotError names what is wrong. */
export function readPilotInput(b: Record<string, unknown>): PilotInput {
  const date = (v: unknown, what: string) => {
    const d = typeof v === "string" ? new Date(v) : null;
    if (!d || Number.isNaN(d.getTime())) throw new PilotError(400, `${what}: a date`);
    return d;
  };
  const ids = Array.isArray(b.spaceIds) && b.spaceIds.every((x) => typeof x === "string") ? (b.spaceIds as string[]) : null;
  if (!ids) throw new PilotError(400, "spaceIds: a list of brand spaces");
  return {
    name: typeof b.name === "string" ? b.name : "",
    spaceIds: ids,
    startsOn: date(b.startsOn, "startsOn"),
    endsOn: date(b.endsOn, "endsOn"),
    baseline: cleanBaseline(b.baseline),
    targets: cleanTargets(b.targets),
  };
}
