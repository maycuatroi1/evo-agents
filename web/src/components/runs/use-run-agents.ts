"use client";

import { useCallback, useDeferredValue, useMemo } from "react";

import type { TraceReveal } from "./agent-trace";
import type { RunEvent } from "./queries";
import type { SessionTab } from "./run-log";
import { useAgentProfile } from "./run-page-state";
import { runTasks, taskOf } from "./run-tasks";

export function useRunAgents(events: readonly RunEvent[], showSession: (tab: SessionTab) => void, setReveal: (reveal: TraceReveal) => void) {
  const deferred = useDeferredValue(events);
  const tasks = useMemo(() => runTasks(deferred), [deferred]);
  const profile = useAgentProfile();
  const found = taskOf(tasks, profile.agent);
  const viewed = found?.kind === "agent" ? found : null;
  const { open, close, agent } = profile;
  const openAgent = useCallback(
    (id: string) => {
      showSession("trace");
      open(id);
    },
    [showSession, open],
  );
  const openMain = useCallback(() => {
    if (agent) close();
    showSession("trace");
  }, [agent, close, showSession]);
  const showCall = useCallback(
    (call: string) => {
      if (agent) close();
      setReveal({ call, seq: null, nonce: Date.now() });
      showSession("trace");
    },
    [agent, close, setReveal, showSession],
  );
  return { tasks, profile, viewed, openAgent, openMain, showCall };
}
