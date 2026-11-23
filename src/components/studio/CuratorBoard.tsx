"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { CURATOR_STEPS, type CycleAction, type Pattern, type Proposal, type Replay } from "@/lib/curator/loop";
import type { SpaceOption } from "./SpacePage";
import { button, card, ghost, SpaceSelect, useSpace } from "./SpaceSelect";

interface Cycle {
  id: string;
  step: string;
  status: string;
  signals: { id: string; source: string; text: string }[];
  patterns: Pattern[];
  proposal: Proposal | null;
  testSet: unknown[];
  replay: Replay | null;
  createdAt: string;
}

const MANAGER = new Set(["creative_director", "cmo"]);

export function CuratorBoard({ spaces }: { spaces: SpaceOption[] }) {
  const { slug, setSlug } = useSpace(spaces);
  const [cycles, setCycles] = useState<Cycle[]>([]);
  const [role, setRole] = useState("");
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      const out = await api<{ cycles: Cycle[]; role: string }>(`/api/spaces/${slug}/curator`);
      setCycles(out.cycles);
      setRole(out.role);
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug]);
  useEffect(() => {
    void load();
  }, [load]);
  // A hub replay that ends, or a Curator proposal of this space's project, refreshes the board.
  useEffect(() => {
    if (!slug) return;
    const source = new EventSource(`/api/spaces/${slug}/events`);
    const refresh = () => void load();
    source.addEventListener("task.result", refresh);
    source.addEventListener("curator.proposal", refresh);
    return () => source.close();
  }, [slug, load]);

  async function act(run: () => Promise<unknown>, done: string) {
    setMessage("");
    try {
      await run();
      setMessage(done);
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }
  const step = (c: Cycle, action: CycleAction) =>
    act(() => api(`/api/curator/${c.id}`, { method: "POST", body: { action } }), `${action}: done`);

  const open = cycles.find((c) => c.status === "open");
  const at = open ? CURATOR_STEPS.findIndex((s) => s.key === open.step) : -1;
  const verdict = open?.replay?.verdict;

  return (
    <div className="mt-4 space-y-4">
      <div className="flex items-center gap-3">
        <SpaceSelect spaces={spaces} value={slug} onChange={setSlug} />
        {!open && role && (
          <button className={button} onClick={() => act(() => api(`/api/spaces/${slug}/curator`, { method: "POST", body: {} }), "Captured.")}>
            Start a cycle
          </button>
        )}
        <button className={ghost} onClick={() => void load()}>
          Refresh
        </button>
      </div>
      {message && <p className="text-sm text-muted">{message}</p>}
      {open && (
        <section className={card}>
          <ol className="flex flex-wrap gap-2 text-sm">
            {CURATOR_STEPS.map((s, i) => (
              <li key={s.key} title={s.hint} className={`rounded-lg border px-3 py-1 ${i <= at ? "border-accent" : "border-line"}`}>
                {i + 1}. {s.label}
              </li>
            ))}
          </ol>
          <p className="mt-3 text-sm">{open.signals.length} notes captured.</p>
          {open.patterns.length > 0 && (
            <ul className="mt-2 space-y-1 text-sm">
              {open.patterns.map((p) => (
                <li key={p.key}>
                  {p.kind}: {p.label} ({p.count})
                </li>
              ))}
            </ul>
          )}
          {open.proposal && (
            <div className="mt-2 text-sm text-muted">
              <p>New banned terms: {open.proposal.addBanned.map((b) => b.term).join(", ") || "none"}</p>
              <p>Templates to update: {open.proposal.prompts.map((p) => p.slug).join(", ") || "none"}</p>
            </div>
          )}
          {open.replay && (
            <p className="mt-2 text-sm">
              Replay ({open.replay.mode === "hub" ? `hub task ${open.replay.taskId}, ${open.replay.state}` : "sandbox"}):{" "}
              {verdict ? `caught ${verdict.armA} of ${verdict.total} now, ${verdict.armB} with the update` : "waiting for its report"}
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            {open.step === "capture" && (
              <button className={button} onClick={() => step(open, "cluster")}>
                Group repeats
              </button>
            )}
            {open.step === "cluster" && (
              <button className={button} onClick={() => step(open, "replay")}>
                Replay on returned work
              </button>
            )}
            {MANAGER.has(role) && open.step === "replay" && (
              <button className={button} disabled={!verdict} onClick={() => step(open, "approve")}>
                Approve the update
              </button>
            )}
            {MANAGER.has(role) && (
              <button className={ghost} onClick={() => step(open, "reject")}>
                Reject
              </button>
            )}
          </div>
        </section>
      )}
      <ul className="divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface text-sm">
        {cycles.filter((c) => c.status !== "open").length === 0 && <li className="p-3 text-muted">No finished cycle yet.</li>}
        {cycles
          .filter((c) => c.status !== "open")
          .map((c) => (
            <li key={c.id} className="flex justify-between p-3">
              <span>{new Date(c.createdAt).toLocaleDateString()}</span>
              <span className="text-muted">
                {c.status}, {c.patterns.length} patterns
              </span>
            </li>
          ))}
      </ul>
    </div>
  );
}
