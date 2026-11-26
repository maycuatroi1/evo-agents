"use client";

import { useCallback, useEffect, useState } from "react";
import { SOPS } from "@/lib/create/flow";
import { api } from "./api";

interface Space {
  slug: string;
  name: string;
  role: string;
}
interface Row {
  id: string;
  title: string;
  sop: string;
  status: string;
}

export function CampaignList({ spaces }: { spaces: Space[] }) {
  const [space, setSpace] = useState(spaces[0]?.slug ?? "");
  const [rows, setRows] = useState<Row[]>([]);
  const [title, setTitle] = useState("");
  const [sop, setSop] = useState<string>(SOPS[0].key);
  const [error, setError] = useState("");
  const canCreate = spaces.find((s) => s.slug === space)?.role !== "viewer";

  const load = useCallback(async () => {
    if (!space) return;
    try {
      setRows((await api<{ campaigns: Row[] }>(`/api/campaigns?space=${encodeURIComponent(space)}`)).campaigns);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [space]);
  useEffect(() => {
    void load();
  }, [load]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const { id } = await api<{ id: string }>("/api/campaigns", { method: "POST", body: { space, title, sop } });
      window.location.href = `/create/${id}`;
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (spaces.length === 0) return <p className="mt-4 text-muted">You are not in a brand space yet: ask an admin to add you.</p>;
  return (
    <div className="mt-4 grid gap-6 lg:grid-cols-[1fr_320px]">
      <section>
        <label className="text-sm text-muted">
          Brand space{" "}
          <select value={space} onChange={(e) => setSpace(e.target.value)} className="ml-2 rounded-lg border border-line bg-surface px-2 py-1">
            {spaces.map((s) => (
              <option key={s.slug} value={s.slug}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <ul className="mt-4 divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface">
          {rows.length === 0 && <li className="p-4 text-sm text-muted">No campaign in this space yet.</li>}
          {rows.map((r) => (
            <li key={r.id}>
              <a href={`/create/${r.id}`} className="flex items-center justify-between p-4 hover:bg-accent-soft">
                <span className="font-medium">{r.title}</span>
                <span className="text-sm text-muted">{SOPS.find((s) => s.key === r.sop)?.label ?? r.sop}</span>
              </a>
            </li>
          ))}
        </ul>
      </section>
      {canCreate && (
        <form onSubmit={create} className="h-fit rounded-[var(--radius-card)] border border-line bg-surface p-4">
          <h2 className="font-semibold">New campaign</h2>
          <input
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Title"
            aria-label="Title"
            className="mt-3 w-full rounded-lg border border-line px-3 py-2"
          />
          <select value={sop} onChange={(e) => setSop(e.target.value)} aria-label="SOP flow" className="mt-3 w-full rounded-lg border border-line px-3 py-2">
            {SOPS.map((s) => (
              <option key={s.key} value={s.key}>
                {s.label}
              </option>
            ))}
          </select>
          <button type="submit" className="mt-3 w-full rounded-full bg-accent px-4 py-2 text-on-accent">
            Start
          </button>
          {error && <p role="alert" className="mt-2 text-sm text-bad">{error}</p>}
        </form>
      )}
    </div>
  );
}
