import type { Worker } from "./queries";

export const BROWSER_FEATURE = "browser";
export const BROWSER_INSTALL_FEATURE = "browser_install";

type Offered = Pick<Worker, "status" | "features" | "browser" | "browser_install">;

export function openBrowserInstall(worker: Pick<Worker, "browser_install">): Worker["browser_install"] {
  const request = worker.browser_install;
  return request && request.ended_at === null ? request : null;
}

export type BrowserInstallOffer =
  | { kind: "installed" }
  | { kind: "open"; phase: "offline" | "installing" }
  | { kind: "ready" }
  | { kind: "blocked"; why: "tooOld" | "revoked" };

export function browserInstallOffer(worker: Offered): BrowserInstallOffer {
  const features = worker.features ?? [];
  if (features.includes(BROWSER_FEATURE) && worker.browser) return { kind: "installed" };
  if (worker.status === "revoked") return { kind: "blocked", why: "revoked" };
  if (openBrowserInstall(worker)) return { kind: "open", phase: worker.status === "offline" ? "offline" : "installing" };
  if (!features.includes(BROWSER_INSTALL_FEATURE)) return { kind: "blocked", why: "tooOld" };
  return { kind: "ready" };
}

export function lastInstallProblem(worker: Pick<Worker, "browser_install">): { outcome: "failed" | "impossible"; reason: string } | null {
  const last = worker.browser_install;
  if (!last || last.ended_at === null || !last.reason) return null;
  return last.outcome === "failed" || last.outcome === "impossible" ? { outcome: last.outcome, reason: last.reason } : null;
}
