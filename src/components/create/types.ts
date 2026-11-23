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
}
export interface View {
  campaign: { id: string; title: string; sop: string; space: string; hubProject: string | null };
  steps: StepRow[];
  versions: VersionRow[];
  pins: PinRow[];
}
