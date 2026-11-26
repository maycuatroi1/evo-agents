import type { AgentId } from "../design/agents";
import type { DlpKind } from "../dlp-kinds";
import type { FormatKey, StepKey } from "../create/flow";

// What the desk keeps in the campaign thread's state, next to the crew's: the C.R.E.A.T.E step the thread stands at,
// each prompt a person sent out masked (the provenance of what came back) and which send made which version.
// Browser-safe: the thread's STATE_SNAPSHOT and STATE_DELTA carry it to every client.

export interface SendRecord {
  /** `send-<n>`, or `task-<key>` for a crew task's output. */
  ref: string;
  at: number;
  step: StepKey;
  /** `hub` (a hub task run) or a connector id. */
  target: string;
  /** The agent the prompt was for. */
  agent: AgentId;
  /** The display name of who approved the send. */
  by: string;
  /** The DLP policy's mode on the send; `checked` for a crew task, which the runtime inspects before every dispatch. */
  mode: "off" | "redact" | "block" | "checked";
  findings: { kind: DlpKind; count: number }[];
  /** The hub task id of a hub send. */
  run: number | null;
}

export interface DeskState {
  step: StepKey | null;
  sends: SendRecord[];
  /** Version id to the ref of the send or task that made it. */
  made: Record<string, string>;
  /** Who started each crew run, by run id: the person whose start let the crew's prompts out. */
  runsBy: Record<string, string>;
}

export const MAX_SENDS = 50;

export function emptyDesk(): DeskState {
  return { step: null, sends: [], made: {}, runsBy: {} };
}

/** The desk part of a thread state, whatever shape an older thread left it in. */
export function deskOf(state: unknown): DeskState {
  const d = (state as { desk?: Partial<DeskState> } | null)?.desk;
  return {
    step: d?.step ?? null,
    sends: Array.isArray(d?.sends) ? d.sends : [],
    made: d?.made && typeof d.made === "object" ? d.made : {},
    runsBy: d?.runsBy && typeof d.runsBy === "object" ? d.runsBy : {},
  };
}

/** The agent a deliverable of this format is for, when the prompt named none. */
export function agentForFormat(format: FormatKey | string): AgentId {
  return format === "pr" ? "copy" : "visual";
}

/** The agent a composer message calls with @, or the fallback. */
export function addressedAgent(text: string, fallback: AgentId): AgentId {
  const m = /(^|\s)@(Lead|BrandGuardian|Compliance|Copywriter|Visual|Producer)\b/.exec(text);
  const byHandle: Record<string, AgentId> = {
    Lead: "lead",
    BrandGuardian: "brand",
    Compliance: "compliance",
    Copywriter: "copy",
    Visual: "visual",
    Producer: "producer",
  };
  return m ? byHandle[m[2]!]! : fallback;
}
