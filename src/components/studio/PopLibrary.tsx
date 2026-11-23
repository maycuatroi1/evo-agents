"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { SOPS } from "@/lib/create/flow";
import type { SpaceOption } from "./SpacePage";
import { button, card, field, ghost, SpaceSelect, useSpace } from "./SpaceSelect";

interface Template {
  id: string;
  slug: string;
  version: number;
  sop: string | null;
  teamSlug: string | null;
  purpose: string;
  organizationContext: string;
  promptDetail: string;
  reuseCount: number;
  versions?: number;
  totalReuse?: number;
  note?: string | null;
}
interface Page {
  total: number;
  page: number;
  pages: number;
  items: Template[];
  teams: { slug: string; name: string }[];
  role: string;
}

const EMPTY = { slug: "", sop: "", teamSlug: "", purpose: "", organizationContext: "", promptDetail: "", note: "" };

export function PopLibrary({ spaces }: { spaces: SpaceOption[] }) {
  const { slug, setSlug } = useSpace(spaces);
  const [q, setQ] = useState("");
  const [sop, setSop] = useState("");
  const [team, setTeam] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Page | null>(null);
  const [open, setOpen] = useState<Template[] | null>(null);
  const [draft, setDraft] = useState(EMPTY);
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    if (!slug) return;
    const params = new URLSearchParams({ q, sop, team, page: String(page) });
    try {
      setData(await api<Page>(`/api/spaces/${slug}/prompts?${params}`));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug, q, sop, team, page]);
  useEffect(() => {
    void load();
  }, [load]);

  async function history(t: Template) {
    setOpen((await api<{ versions: Template[] }>(`/api/spaces/${slug}/prompts/${t.slug}`)).versions);
  }

  async function use(t: Template) {
    try {
      const { text } = await api<{ text: string }>(`/api/prompts/${t.id}/use`, { method: "POST", body: {} });
      await navigator.clipboard?.writeText(text).catch(() => undefined);
      setMessage(`${t.slug} v${t.version} copied, reuse counted.`);
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  function edit(t: Template) {
    setDraft({
      slug: t.slug,
      sop: t.sop ?? "",
      teamSlug: t.teamSlug ?? "",
      purpose: t.purpose,
      organizationContext: t.organizationContext,
      promptDetail: t.promptDetail,
      note: "",
    });
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    try {
      const out = await api<{ slug: string; version: number }>(`/api/spaces/${slug}/prompts`, {
        method: "POST",
        body: { ...draft, sop: draft.sop || null, teamSlug: draft.teamSlug || null, note: draft.note || undefined },
      });
      setMessage(`Saved ${out.slug} v${out.version}.`);
      setDraft(EMPTY);
      await load();
    } catch (err) {
      setMessage((err as Error).message);
    }
  }

  const canWrite = data && data.role !== "viewer";
  const set = (k: keyof typeof EMPTY) => (e: { target: { value: string } }) => setDraft({ ...draft, [k]: e.target.value });

  return (
    <div className="mt-4 space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <SpaceSelect spaces={spaces} value={slug} onChange={(s) => (setSlug(s), setPage(1))} />
        <input className={`${field} max-w-xs`} placeholder="Search purpose, context, detail" value={q} onChange={(e) => (setQ(e.target.value), setPage(1))} />
        <select className={`${field} max-w-48`} value={sop} onChange={(e) => (setSop(e.target.value), setPage(1))} aria-label="SOP">
          <option value="">Every SOP</option>
          {SOPS.map((s) => (
            <option key={s.key} value={s.key}>
              {s.label}
            </option>
          ))}
        </select>
        <select className={`${field} max-w-48`} value={team} onChange={(e) => (setTeam(e.target.value), setPage(1))} aria-label="Team">
          <option value="">Every team</option>
          {data?.teams.map((t) => (
            <option key={t.slug} value={t.slug}>
              {t.name}
            </option>
          ))}
        </select>
        {data && <span className="text-sm text-muted">{data.total} templates</span>}
      </div>
      {message && <p className="text-sm text-muted">{message}</p>}
      <div className="grid gap-4 lg:grid-cols-[1fr_380px]">
        <section>
          <ul className="divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface">
            {data?.items.length === 0 && <li className="p-4 text-sm text-muted">No template matches.</li>}
            {data?.items.map((t) => (
              <li key={t.slug} className="p-4">
                <div className="flex items-center justify-between gap-2">
                  <button className="text-left font-medium hover:underline" onClick={() => history(t)}>
                    {t.slug} <span className="text-sm text-muted">v{t.version}</span>
                  </button>
                  <span className="text-sm text-muted">
                    {t.sop ?? "any SOP"}, {t.teamSlug ?? "any team"}, used {t.totalReuse}
                  </span>
                </div>
                <p className="mt-1 text-sm">{t.purpose}</p>
                <div className="mt-2 flex gap-2">
                  {canWrite && (
                    <>
                      <button className={ghost} onClick={() => use(t)}>
                        Use
                      </button>
                      <button className={ghost} onClick={() => edit(t)}>
                        New version
                      </button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
          {data && data.pages > 1 && (
            <div className="mt-3 flex items-center gap-2 text-sm">
              <button className={ghost} disabled={page <= 1} onClick={() => setPage(page - 1)}>
                Previous
              </button>
              Page {data.page} of {data.pages}
              <button className={ghost} disabled={page >= data.pages} onClick={() => setPage(page + 1)}>
                Next
              </button>
            </div>
          )}
        </section>
        <aside className="space-y-4">
          {open && (
            <div className={card}>
              <h2 className="font-semibold">{open[0]?.slug}: versions</h2>
              <ol className="mt-2 space-y-2 text-sm">
                {open.map((v) => (
                  <li key={v.id}>
                    <span className="font-medium">v{v.version}</span>, used {v.reuseCount}
                    {v.note ? `: ${v.note}` : ""}
                    <p className="whitespace-pre-wrap text-muted">{v.promptDetail}</p>
                  </li>
                ))}
              </ol>
            </div>
          )}
          {canWrite && (
            <form onSubmit={save} className={`${card} space-y-2`}>
              <h2 className="font-semibold">Template</h2>
              <input required className={field} placeholder="slug" value={draft.slug} onChange={set("slug")} />
              <select className={field} value={draft.sop} onChange={set("sop")} aria-label="Template SOP">
                <option value="">Any SOP</option>
                {SOPS.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.label}
                  </option>
                ))}
              </select>
              <select className={field} value={draft.teamSlug} onChange={set("teamSlug")} aria-label="Template team">
                <option value="">Any team</option>
                {data?.teams.map((t) => (
                  <option key={t.slug} value={t.slug}>
                    {t.name}
                  </option>
                ))}
              </select>
              <textarea required className={field} placeholder="Purpose" value={draft.purpose} onChange={set("purpose")} />
              <textarea required className={field} placeholder="Organization context" value={draft.organizationContext} onChange={set("organizationContext")} />
              <textarea required className={`${field} min-h-24`} placeholder="Prompt detail" value={draft.promptDetail} onChange={set("promptDetail")} />
              <input className={field} placeholder="What changed (optional)" value={draft.note} onChange={set("note")} />
              <button className={button}>Save a version</button>
            </form>
          )}
        </aside>
      </div>
    </div>
  );
}
