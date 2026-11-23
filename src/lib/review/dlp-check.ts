import { createHash } from "node:crypto";
import type { Inspection } from "../dlp-kinds";

// The DLP gate asks the hub to inspect the live versions' text only when someone signs or asks for a check, and keeps
// the answer with the hash of the text it read. A view of the review reads that answer back while the text is the
// same, so opening the page sends nothing to the hub, and a viewer without the right to inspect sees the last result.

export interface DlpCheck {
  hash: string;
  inspection: Inspection;
  at: string;
}

export function textHash(text: string): string {
  return createHash("sha256").update(text).digest("hex");
}

/** The kept inspection when it read this very text; null when there is none or the text changed since. */
export function cachedInspection(check: DlpCheck | null | undefined, text: string): Inspection | null {
  return check && check.hash === textHash(text) ? check.inspection : null;
}

/** Why the DLP gate has no inspection to read, for its detail line. */
export function missingReason(check: DlpCheck | null | undefined, hasHub: boolean): string {
  if (!hasHub) return "the space has no hub project to inspect with";
  return check ? "the live versions changed since the last check: run the check" : "not checked yet: run the check";
}
