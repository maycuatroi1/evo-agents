import type { Translate } from "../i18n";
import type { MessageKey } from "../i18n/vi";

// Who answered a part that asks the model through the hub (./answer.ts) and falls back to its rule reader, as data
// and as the screens say it. Free of server imports, so the browser's components read it too.

/** Who answered: the model through a hub task run, or the rule reader and why the model did not. */
export type AnsweredBy =
  | { path: "model"; taskId: string; ms: number }
  | { path: "rules"; reason: FallbackReason; detail?: string };

export type FallbackReason = "no_project" | "blocked" | "failed" | "timeout" | "invalid";

export const FALLBACK_REASONS: readonly FallbackReason[] = ["no_project", "blocked", "failed", "timeout", "invalid"];

/** Who answered, as a screen says it: "model via the hub" or "rule reader" with the reason. */
export function answeredText(by: AnsweredBy, t: Translate): string {
  return by.path === "model"
    ? t("answer.model", { task: by.taskId, s: (by.ms / 1000).toFixed(1) })
    : t("answer.rules", { reason: t(`answer.reason.${by.reason}` as MessageKey) });
}

/** The tool line a chat shows for who answered. */
export function answerLine(by: AnsweredBy, t: Translate): { tool: string; summary: string; result: string; tone: "ok" | "warn" } {
  return {
    tool: by.path === "model" ? "hub.task_run" : "rules.reader",
    summary: answeredText(by, t),
    result: by.path === "model" ? t("answer.path.model") : t("answer.path.rules"),
    tone: by.path === "model" ? "ok" : "warn",
  };
}
