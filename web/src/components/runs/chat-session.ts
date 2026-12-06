import type { ApiSource } from "@/lib/queries";

import { type Run, runsQuery } from "./queries";

export const SESSION_TURNS = 200;

export function isSessionTurn(run: Run): boolean {
  return run.kind === "chat" && typeof run.session_run_id === "number";
}

export function hasOtherTurns(run: Run): boolean {
  return isSessionTurn(run) && (run.session_turns ?? 1) > 1;
}

export function turnText(title: string | null | undefined, sessionTitle: string | null | undefined, agent: string | null | undefined): string | null {
  if (!title) return null;
  const lead = agent ? `@${agent} in ` : null;
  if (!lead || !sessionTitle?.startsWith(lead)) return title;
  const cut = sessionTitle.indexOf(": ", lead.length);
  if (cut < 0) return title;
  const shared = sessionTitle.slice(0, cut + 2);
  return title.startsWith(shared) && title.length > shared.length ? title.slice(shared.length) : title;
}

export function turnsInOrder(runs: readonly Run[]): Run[] {
  return [...runs].sort((a, b) => (a.session_turn ?? 0) - (b.session_turn ?? 0) || a.id - b.id);
}

export const sessionTurnsQuery = (api: ApiSource, project: string, sessionRunId: number) =>
  runsQuery(api, project, { sessionRunId, limit: SESSION_TURNS });
