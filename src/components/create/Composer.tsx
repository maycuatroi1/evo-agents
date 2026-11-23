"use client";

import { useState } from "react";
import { CONNECTORS } from "@/lib/ai/catalog";
import type { StepKey } from "@/lib/create/flow";
import { KIND_LABELS, type Inspection } from "@/lib/dlp-kinds";
import { ApiError, api } from "./api";

type Sent =
  | { kind: "task"; task: { task_id: number; state: string } }
  | { kind: "generation"; generation: { mode: string; text: string; url: string | null } };

/** The prompt composer: the hub's DLP policy shows what it masks or blocks before anything is sent out. */
export function Composer({ campaign, project, step, locked }: { campaign: string; project: string | null; step: StepKey; locked: boolean }) {
  const [text, setText] = useState("");
  const [target, setTarget] = useState("hub");
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [sent, setSent] = useState<Sent | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      if (e instanceof ApiError && e.body.inspection) setInspection(e.body.inspection as Inspection);
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const inspect = () =>
    run(async () => {
      setSent(null);
      setInspection(
        await api<Inspection>(`/api/hub/projects/${encodeURIComponent(project ?? "")}/dlp/inspect`, { method: "POST", body: { text } }),
      );
    });
  const send = () =>
    run(async () => {
      const out = await api<{ inspection: Inspection; result: Sent }>(`/api/campaigns/${campaign}/dispatch`, {
        method: "POST",
        body: { step, target, text },
      });
      setInspection(out.inspection);
      setSent(out.result);
    });

  if (!project) return <p className="text-sm text-muted">This space has no hub project: the composer is off.</p>;
  return (
    <section aria-label="Prompt composer" className="rounded-[var(--radius-card)] border border-line bg-surface p-4">
      <h2 className="font-semibold">Prompt composer</h2>
      <textarea
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setInspection(null);
        }}
        rows={7}
        aria-label="Prompt"
        className="mt-2 w-full rounded-lg border border-line p-2 text-sm"
      />
      <select value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Send to" className="mt-2 w-full rounded-lg border border-line px-2 py-1 text-sm">
        <option value="hub">Hub agent (task run)</option>
        {CONNECTORS.map((c) => (
          <option key={c.id} value={c.id}>
            {c.label} ({c.capability})
          </option>
        ))}
      </select>
      <div className="mt-2 flex gap-2">
        <button type="button" disabled={busy || !text.trim()} onClick={inspect} className="rounded-full border border-line px-3 py-1 text-sm">
          Check DLP
        </button>
        <button
          type="button"
          disabled={busy || locked || !inspection || inspection.blocked}
          onClick={send}
          className="rounded-full bg-accent px-3 py-1 text-sm text-white disabled:opacity-40"
        >
          Send
        </button>
      </div>
      {inspection && (
        <div className="mt-3 text-sm" aria-live="polite">
          <p className={inspection.blocked ? "font-medium text-red-600" : "text-muted"}>
            {inspection.blocked
              ? "Blocked: the policy stops this text. Remove the fields below to send it."
              : inspection.mode === "off"
                ? "The project's DLP policy is off."
                : inspection.findings.length
                  ? "Masked before it leaves:"
                  : "Nothing confidential found."}
          </p>
          <ul className="mt-1 list-disc pl-5">
            {inspection.findings.map((f) => (
              <li key={f.kind}>
                {KIND_LABELS[f.kind] ?? f.kind}: {f.count}
              </li>
            ))}
          </ul>
          {!inspection.blocked && inspection.findings.length > 0 && (
            <pre className="mt-2 whitespace-pre-wrap rounded-lg bg-canvas p-2 text-xs">{inspection.text}</pre>
          )}
        </div>
      )}
      {sent?.kind === "task" && <p className="mt-2 text-sm">Task run {sent.task.task_id}: {sent.task.state}</p>}
      {sent?.kind === "generation" && (
        <div className="mt-2 text-sm">
          <p className="text-xs text-muted">{sent.generation.mode === "sandbox" ? "Sandbox output" : "Output"}</p>
          <pre className="whitespace-pre-wrap">{sent.generation.text}</pre>
          {sent.generation.url && <p className="break-all text-xs text-muted">{sent.generation.url}</p>}
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-red-600">{error}</p>}
    </section>
  );
}
