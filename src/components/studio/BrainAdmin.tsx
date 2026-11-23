"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import type { SpaceOption } from "./SpacePage";
import { button, card, field, ghost, SpaceSelect, useSpace } from "./SpaceSelect";

interface Layer {
  layer: number;
  title: string;
  body: string;
}
interface Standard {
  code: string;
  label: string;
  kind: string;
  value: string;
}
interface BrainView {
  brain: { name: string; layers: Layer[]; banned: { term: string; reason?: string }[]; standards: Standard[] };
  hash: string;
  role: string;
  sync: { hubProject: string | null; syncedAt: string | null; hubVersion: number | null; changedHere: boolean };
}
interface Check {
  passed: boolean;
  banned: { term: string; reason?: string; count: number }[];
  standards: { code: string; label: string; passed: boolean; detail: string }[];
}

const ADMIN = new Set(["creative_director", "cmo"]);

// Banned terms and standards edit as lines: "term: reason" and "code | kind | value | label".
const bannedText = (b: BrainView["brain"]["banned"]) => b.map((t) => (t.reason ? `${t.term}: ${t.reason}` : t.term)).join("\n");
const standardsText = (s: Standard[]) => s.map((x) => [x.code, x.kind, x.value, x.label].join(" | ")).join("\n");
const lines = (t: string) => t.split("\n").map((l) => l.trim()).filter(Boolean);

export function BrainAdmin({ spaces }: { spaces: SpaceOption[] }) {
  const { slug, setSlug } = useSpace(spaces);
  const [view, setView] = useState<BrainView | null>(null);
  const [layers, setLayers] = useState<Layer[]>([]);
  const [banned, setBanned] = useState("");
  const [standards, setStandards] = useState("");
  const [text, setText] = useState("");
  const [check, setCheck] = useState<Check | null>(null);
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      const v = await api<BrainView>(`/api/spaces/${slug}/brain`);
      setView(v);
      setLayers(v.brain.layers);
      setBanned(bannedText(v.brain.banned));
      setStandards(standardsText(v.brain.standards));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug]);
  useEffect(() => {
    void load();
  }, [load]);

  const admin = view ? ADMIN.has(view.role) : false;

  async function save() {
    setMessage("");
    try {
      await api(`/api/spaces/${slug}/brain`, {
        method: "PUT",
        body: {
          base: view?.hash,
          layers,
          banned: lines(banned).map((l) => {
            const at = l.indexOf(":");
            return at < 0 ? { term: l } : { term: l.slice(0, at).trim(), reason: l.slice(at + 1).trim() || undefined };
          }),
          standards: lines(standards).map((l) => {
            const [code = "", kind = "", value = "", ...label] = l.split("|").map((p) => p.trim());
            return { code, kind, value, label: label.join(" | ") };
          }),
        },
      });
      setMessage("Saved.");
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  async function sync(prefer?: "hub" | "workspace") {
    setMessage("");
    try {
      const out = await api<{ action: string; version: number }>(`/api/spaces/${slug}/brain/sync`, { method: "POST", body: prefer ? { prefer } : {} });
      setMessage(out.action === "none" ? "Already in sync." : `Synced (${out.action}), hub version ${out.version}.`);
      await load();
    } catch (e) {
      const body = (e as { body?: { route?: string; message?: string } }).body;
      setMessage(body?.route ? `${body.message} (${body.route})` : (body?.message ?? (e as Error).message));
    }
  }

  async function runCheck() {
    try {
      setCheck(await api<Check>(`/api/spaces/${slug}/brain/check`, { method: "POST", body: { text } }));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }

  return (
    <div className="mt-4 space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <SpaceSelect spaces={spaces} value={slug} onChange={setSlug} />
        {view?.sync.hubProject && (
          <span className="text-sm text-muted">
            Knowledge graph: {view.sync.syncedAt ? `hub version ${view.sync.hubVersion}` : "never synced"}
            {view.sync.changedHere ? ", changed here since" : ""}
          </span>
        )}
        {admin && view?.sync.hubProject && (
          <>
            <button className={ghost} onClick={() => sync()}>
              Sync with the hub
            </button>
            <button className={ghost} onClick={() => sync("hub")}>
              Take the hub&apos;s
            </button>
            <button className={ghost} onClick={() => sync("workspace")}>
              Keep this one
            </button>
          </>
        )}
      </div>
      {message && <p className="text-sm text-muted">{message}</p>}
      <div className="grid gap-4 lg:grid-cols-[1fr_360px]">
        <section className="space-y-3">
          {layers.map((l, i) => (
            <div key={l.layer} className={card}>
              <input
                className={`${field} font-semibold`}
                value={l.title}
                disabled={!admin}
                onChange={(e) => setLayers(layers.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)))}
                aria-label={`Layer ${l.layer} title`}
              />
              <textarea
                className={`${field} mt-2 min-h-24`}
                value={l.body}
                disabled={!admin}
                onChange={(e) => setLayers(layers.map((x, j) => (j === i ? { ...x, body: e.target.value } : x)))}
                aria-label={`Layer ${l.layer} body`}
              />
            </div>
          ))}
          <div className={card}>
            <h2 className="font-semibold">Banned terms (layer 2)</h2>
            <p className="text-xs text-muted">One per line: term: reason</p>
            <textarea className={`${field} mt-2 min-h-24`} value={banned} disabled={!admin} onChange={(e) => setBanned(e.target.value)} />
          </div>
          <div className={card}>
            <h2 className="font-semibold">Leadership standards (layer 5)</h2>
            <p className="text-xs text-muted">One per line: code | requires, forbids, max_words or min_words | value | label</p>
            <textarea className={`${field} mt-2 min-h-24`} value={standards} disabled={!admin} onChange={(e) => setStandards(e.target.value)} />
          </div>
          {admin && (
            <button className={button} onClick={save}>
              Save the brain
            </button>
          )}
        </section>
        <aside className={`${card} h-fit`}>
          <h2 className="font-semibold">Check a text</h2>
          <textarea className={`${field} mt-2 min-h-32`} value={text} onChange={(e) => setText(e.target.value)} />
          <button className={`${button} mt-2`} disabled={!text.trim()} onClick={runCheck}>
            Check
          </button>
          {check && (
            <div className="mt-3 text-sm">
              <p className="font-medium">{check.passed ? "Passes the brain." : "Does not pass."}</p>
              <ul className="mt-2 space-y-1">
                {check.banned.map((b) => (
                  <li key={b.term}>
                    Banned: {b.term} ({b.count}){b.reason ? `, ${b.reason}` : ""}
                  </li>
                ))}
                {check.standards.map((s) => (
                  <li key={s.code}>
                    {s.passed ? "Met" : "Not met"}: {s.label} ({s.detail})
                  </li>
                ))}
              </ul>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
