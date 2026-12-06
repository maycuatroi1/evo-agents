import type { CheckOutcome, ReleaseCheck, ReleaseCycle, ReleaseStatus, ReleaseTag } from "./queries";

export const ACTIONS_PERMISSION = "actions_permission";
const GITHUB = "https://github.com";

export function releaseRights(viewer: { role: string | null } | null): { admin: boolean } {
  return { admin: viewer?.role === "admin" };
}

export function shortCommit(commit: string | null | undefined): string {
  return (commit ?? "").slice(0, 7);
}

export function githubRepoUrl(repo: string | null | undefined): string | null {
  return repo ? `${GITHUB}/${repo}` : null;
}

export function githubTagUrl(repo: string | null | undefined, tag: string): string | null {
  return repo ? `${GITHUB}/${repo}/tree/${encodeURIComponent(tag)}` : null;
}

export function githubCommitUrl(repo: string | null | undefined, commit: string | null | undefined): string | null {
  return repo && commit ? `${GITHUB}/${repo}/commit/${commit}` : null;
}

export function safeUrl(url: string | null | undefined): string | null {
  return url && /^https?:\/\//i.test(url) ? url : null;
}

export function lacksActions(status: Pick<ReleaseStatus, "cycle" | "last_check">): boolean {
  const tags = status.cycle?.tags ?? [];
  return tags.some((tag) => (tag.problem ?? "").startsWith(ACTIONS_PERMISSION)) || (status.last_check?.reason ?? "").includes(ACTIONS_PERMISSION);
}

export function outcomeTone(outcome: CheckOutcome): "neutral" | "attention" | "danger" {
  if (outcome === "error") return "danger";
  if (outcome === "paused" || outcome === "owner") return "attention";
  return "neutral";
}

export function publishedTag(cycle: Pick<ReleaseCycle, "state" | "tags">): ReleaseTag | null {
  if (cycle.state !== "published") return null;
  return [...cycle.tags].reverse().find((tag) => tag.ci_state === "passed") ?? null;
}

export function watchedTag(cycle: Pick<ReleaseCycle, "tags">): ReleaseTag | null {
  return cycle.tags.at(-1) ?? null;
}

export function failedShown(tag: Pick<ReleaseTag, "failed_tests">, limit = 5): { shown: string[]; more: number } {
  return { shown: tag.failed_tests.slice(0, limit), more: Math.max(tag.failed_tests.length - limit, 0) };
}

export function hasTagDetail(tag: Pick<ReleaseTag, "failed_tests" | "problem" | "infra">): boolean {
  return tag.failed_tests.length > 0 || tag.problem !== null || tag.infra;
}

export function openedCycle(check: Pick<ReleaseCheck, "outcome" | "cycle_id">): number | null {
  return check.outcome === "opened" ? check.cycle_id : null;
}
