"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { TIER_LABELS, TIERS, type Tier } from "@/lib/review/signoff";
import type { SpaceOption } from "./SpacePage";
import { button, card, field, ghost, SpaceSelect, useSpace } from "./SpaceSelect";

interface Campaign {
  id: string;
  title: string;
  status: string;
}
interface Review {
  heads: { id: string; format: string; version: number }[];
  gates: { key: string; label: string; passed: boolean; detail: string }[];
  gatesPassed: boolean;
  role: string;
  signoff: {
    status: "open" | "approved" | "returned";
    round: number;
    next: Tier | null;
    signed: { tier: Tier; decision: string; note?: string | null }[];
    reason?: string | null;
  };
}

export function ReviewBoard({ spaces }: { spaces: SpaceOption[] }) {
  const { slug, setSlug } = useSpace(spaces);
  const [rows, setRows] = useState<Campaign[]>([]);
  const [picked, setPicked] = useState<string>("");
  const [review, setReview] = useState<Review | null>(null);
  const [note, setNote] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (!slug) return;
    api<{ campaigns: Campaign[] }>(`/api/campaigns?space=${encodeURIComponent(slug)}`)
      .then((r) => setRows(r.campaigns))
      .catch((e: Error) => setMessage(e.message));
  }, [slug]);

  const load = useCallback(async () => {
    if (!picked) return setReview(null);
    try {
      setReview(await api<Review>(`/api/campaigns/${picked}/review`));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [picked]);
  useEffect(() => {
    void load();
  }, [load]);

  async function signIt(decision: "approved" | "changes_requested") {
    setMessage("");
    try {
      await api(`/api/campaigns/${picked}/review`, { method: "POST", body: { decision, note: note || undefined } });
      setNote("");
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  async function checkDlp() {
    setMessage("");
    try {
      setReview(await api<Review>(`/api/campaigns/${picked}/review/dlp`, { method: "POST" }));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  const s = review?.signoff;
  return (
    <div className="mt-4 space-y-4">
      <SpaceSelect spaces={spaces} value={slug} onChange={(v) => (setSlug(v), setPicked(""))} />
      {message && <p className="text-sm text-muted">{message}</p>}
      <div className="grid gap-4 lg:grid-cols-[300px_1fr]">
        <ul className="h-fit divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface">
          {rows.length === 0 && <li className="p-4 text-sm text-muted">No campaign in this space yet.</li>}
          {rows.map((r) => (
            <li key={r.id}>
              <button onClick={() => setPicked(r.id)} className={`flex w-full justify-between p-3 text-left ${picked === r.id ? "bg-accent-soft" : ""}`}>
                <span className="font-medium">{r.title}</span>
                <span className="text-sm text-muted">{r.status}</span>
              </button>
            </li>
          ))}
        </ul>
        {review && s && (
          <section className="space-y-4">
            <div className={card}>
              <h2 className="font-semibold">The seven gates</h2>
              <ul className="mt-2 space-y-1 text-sm">
                {review.gates.map((g) => (
                  <li key={g.key} className="flex justify-between gap-3">
                    <span>
                      {g.passed ? "Pass" : "Fail"}: {g.label}
                    </span>
                    <span className="text-muted">{g.detail}</span>
                  </li>
                ))}
              </ul>
              {review.role !== "viewer" && review.role !== "member" && (
                <button className={`${ghost} mt-2`} onClick={() => void checkDlp()}>
                  Run the DLP check
                </button>
              )}
              <p className="mt-2 text-xs text-muted">
                Live versions: {review.heads.map((h) => `${h.format} v${h.version}`).join(", ") || "none"}
              </p>
            </div>
            <div className={card}>
              <h2 className="font-semibold">Sign-off, round {s.round}</h2>
              <ol className="mt-2 flex flex-wrap gap-2 text-sm">
                {TIERS.map((t) => {
                  const done = s.signed.find((x) => x.tier === t);
                  return (
                    <li key={t} className={`rounded-lg border border-line px-3 py-1 ${s.next === t ? "border-accent" : ""}`}>
                      {TIER_LABELS[t]}: {done ? (done.decision === "approved" ? "approved" : "changes requested") : s.next === t ? "next" : "waiting"}
                    </li>
                  );
                })}
              </ol>
              {s.status === "approved" && <p className="mt-2 text-sm">Approved at every level: ready to publish.</p>}
              {s.status === "returned" && <p className="mt-2 text-sm">Returned: {s.reason}. A new version opens the next round.</p>}
              {s.status === "open" && review.role !== "viewer" && review.role !== "member" && (
                <div className="mt-3 space-y-2">
                  <textarea className={field} placeholder="Note (needed to request changes)" value={note} onChange={(e) => setNote(e.target.value)} />
                  <div className="flex gap-2">
                    <button className={button} disabled={!review.gatesPassed} onClick={() => signIt("approved")}>
                      Approve as {s.next ? TIER_LABELS[s.next] : ""}
                    </button>
                    <button className={ghost} disabled={!note.trim()} onClick={() => signIt("changes_requested")}>
                      Request changes
                    </button>
                  </div>
                </div>
              )}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
