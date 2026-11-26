import type { FormatKey, StepKey } from "@/lib/create/flow";

export interface StepRow {
  step: StepKey;
  payload: Record<string, unknown>;
  score: number | null;
}
export interface VersionRow {
  id: string;
  version: number;
  format: FormatKey;
  body: string | null;
  assetId: string | null;
  note: string | null;
  reverted: boolean;
  createdBy: string;
  createdAt: string;
}
export interface PinRow {
  id: string;
  versionId: string;
  kind: "frame" | "timecode";
  x: number | null;
  y: number | null;
  timeMs: number | null;
  body: string;
  author: string;
  resolved: number;
}
export interface View {
  campaign: { id: string; title: string; sop: string; status: string; space: string; hubProject: string | null };
  steps: StepRow[];
  versions: VersionRow[];
  pins: PinRow[];
  /** Version author id to display name. */
  people: Record<string, string>;
}
