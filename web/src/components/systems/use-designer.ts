"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";

import { agentsQuery } from "@/lib/agent-queries";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import {
  type History,
  historyOf,
  onlyRenamed,
  push,
  redo,
  renamed,
  sameSpec,
  type Spec,
  specOf,
  type SystemOut,
  type SystemProblem,
  undo,
  withNode,
} from "@/lib/systems";
import { putSystem, REVISION_CONFLICT, systemKeys, systemQuery, validateSystem } from "@/lib/systems-queries";

const CHECK_AFTER_MS = 400;

export type Selection = { node: string } | { edge: number } | null;
export type SaveState = { status: "idle" | "saving" } | { status: "failed"; error: unknown };

function isProblem(value: unknown): value is SystemProblem {
  return typeof value === "object" && value !== null && "level" in value && "message" in value;
}

export function useDesigner(project: string, system: SystemOut) {
  const queryClient = useQueryClient();
  const [base, setBase] = useState(() => ({ revision: system.revision, spec: specOf(system.spec) }));
  const [history, setHistory] = useState<History>(() => historyOf(specOf(system.spec)));
  const [selection, setSelection] = useState<Selection>(null);
  const [problems, setProblems] = useState<SystemProblem[]>(system.problems);
  const [checking, setChecking] = useState(false);
  const [save, setSave] = useState<SaveState>({ status: "idle" });
  const [conflict, setConflict] = useState<{ revision: number | null } | null>(null);
  const spec = history.present;
  const dirty = !sameSpec(spec, base.spec);
  const agents = useQuery(agentsQuery(browserApi, project));

  const latest = useMemo(
    () => new Map((agents.data ?? []).filter((agent) => agent.deleted_at === null).map((agent) => [agent.handle, agent.version])),
    [agents.data],
  );

  const [seen, setSeen] = useState(system.revision);
  if (system.revision !== seen) {
    setSeen(system.revision);
    const next = specOf(system.spec);
    if (!dirty) {
      setBase({ revision: system.revision, spec: next });
      setHistory(historyOf(next));
      setProblems(system.problems);
    } else if (onlyRenamed(base.spec, next)) {
      setBase({ revision: system.revision, spec: next });
      setHistory((current) => renamed(current, next.name));
    }
  }

  // The hub checks the draft a moment after it last changed; a later change cancels the check under way.
  useEffect(() => {
    const control = new AbortController();
    const timer = window.setTimeout(() => {
      setChecking(true);
      validateSystem(browserApi(), project, spec, system.slug, control.signal)
        .then((checked) => setProblems(checked.problems))
        .catch(() => undefined) // the last problems stay; the save says what the hub refuses
        .finally(() => {
          if (!control.signal.aborted) setChecking(false);
        });
    }, CHECK_AFTER_MS);
    return () => {
      window.clearTimeout(timer);
      control.abort();
    };
  }, [project, system.slug, spec]);

  const change = useCallback((next: Spec | ((current: Spec) => Spec)) => {
    setSave({ status: "idle" });
    setHistory((current) => push(current, typeof next === "function" ? next(current.present) : next));
  }, []);

  const write = useCallback(
    async (next: Spec, revision: number): Promise<boolean> => {
      setSave({ status: "saving" });
      try {
        const written = await putSystem(browserApi(), project, system.slug, next, revision);
        const saved = specOf(written.spec);
        setSeen(written.revision);
        setBase({ revision: written.revision, spec: saved });
        // The hub's spec is the draft as it is now: a step it keeps for undo would be the same.
        setHistory((current) => (sameSpec(current.present, saved) ? current : push(current, saved)));
        setProblems(written.problems);
        setConflict(null);
        setSave({ status: "idle" });
        queryClient.setQueryData(systemKeys.one(project, system.slug), written);
        void queryClient.invalidateQueries({ queryKey: systemKeys.list(project) });
        return true;
      } catch (error) {
        if (isApiError(error) && error.status === 409 && error.info.code === REVISION_CONFLICT) {
          setConflict({ revision: null });
          void queryClient.fetchQuery({ ...systemQuery(browserApi, project, system.slug), staleTime: 0 }).then(
            (held) => setConflict({ revision: held.revision }),
            () => undefined,
          );
        }
        if (isApiError(error) && error.status === 422 && error.info.detail?.every(isProblem)) setProblems(error.info.detail);
        setSave({ status: "failed", error });
        return false;
      }
    },
    [project, system.slug, queryClient],
  );

  const saveDraft = useCallback(() => write(history.present, base.revision), [write, history.present, base.revision]);

  const pin = useCallback(
    (id: string, version: number): Promise<boolean> => {
      const clean = !dirty && conflict === null;
      const next = withNode(history.present, id, { version });
      change(next);
      return clean ? write(next, base.revision) : Promise.resolve(false);
    },
    [dirty, conflict, history.present, base.revision, change, write],
  );

  const loadLatest = useCallback(async () => {
    const held = await queryClient.fetchQuery({ ...systemQuery(browserApi, project, system.slug), staleTime: 0 });
    const next = specOf(held.spec);
    setSeen(held.revision);
    setBase({ revision: held.revision, spec: next });
    setHistory(historyOf(next));
    setProblems(held.problems);
    setSelection(null);
    setConflict(null);
    setSave({ status: "idle" });
  }, [queryClient, project, system.slug]);

  const keepMine = useCallback(() => {
    if (conflict?.revision == null) return;
    const revision = conflict.revision;
    const held = queryClient.getQueryData(systemQuery(browserApi, project, system.slug).queryKey);
    setSeen(revision);
    setBase({ revision, spec: held ? specOf(held.spec) : base.spec });
    setConflict(null);
    setSave({ status: "idle" });
  }, [conflict, queryClient, project, system.slug, base.spec]);

  return {
    spec,
    revision: base.revision,
    dirty,
    canUndo: history.past.length > 0,
    canRedo: history.future.length > 0,
    undo: () => setHistory(undo),
    redo: () => setHistory(redo),
    change,
    selection,
    select: setSelection,
    problems,
    checking,
    save,
    saveDraft,
    pin,
    conflict,
    loadLatest,
    keepMine,
    latest,
    agents: agents.data ?? [],
  };
}

export type Designer = ReturnType<typeof useDesigner>;
