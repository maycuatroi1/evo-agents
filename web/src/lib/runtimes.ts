import { useTranslations } from "next-intl";
import { useCallback } from "react";

export const CORE_RUNTIMES = ["claude-code", "opencode", "codex"] as const;
export type CoreRuntime = (typeof CORE_RUNTIMES)[number];

export type RequestedRuntime = "any" | CoreRuntime;

export function isCoreRuntime(name: string): name is CoreRuntime {
  return (CORE_RUNTIMES as readonly string[]).includes(name);
}

export function useRuntimeName(): (runtime: string) => string {
  const t = useTranslations("runs.runtime");
  return useCallback((runtime: string) => (runtime === "any" || isCoreRuntime(runtime) ? t(runtime) : runtime), [t]);
}
