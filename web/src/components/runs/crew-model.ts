import type { Schemas } from "./run-types";

export type CrewRun = Schemas["CrewRun"];
export type CrewAsked = Schemas["CrewAsked"];
export type RunCrew = Schemas["RunCrew"];

export function crewRank(row: Pick<CrewRun, "state" | "needs_person">): number {
  if (row.needs_person) return 0;
  if (row.state === "failed" || row.state === "lost" || row.state === "cancelled") return 1;
  if (row.state === "done" || row.state === "ended") return 3;
  return 2;
}

export function crewOrder<T extends Pick<CrewRun, "state" | "needs_person">>(rows: readonly T[]): T[] {
  return rows.map((row, index) => ({ row, index })).sort((a, b) => crewRank(a.row) - crewRank(b.row) || a.index - b.index).map(({ row }) => row);
}

export function hasCrew(crew: RunCrew): boolean {
  return crew.asked_by !== null || crew.asked.length > 0 || crew.trace !== null || crew.orchestrator_threads.length > 0;
}
