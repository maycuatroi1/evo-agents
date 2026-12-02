"use client";

import { useId, useState } from "react";
import type { Role } from "@/db/access";
import { GATE_CATALOGUE, PROPOSAL_GATES } from "@/lib/review/gates";
import type { Level } from "@/lib/review/config";
import { api } from "../create/api";
import { Button } from "../ui/Button";
import { useT } from "../ui/PrefsProvider";
import { gateLabel, levelLabel } from "./labels";

// The chain and the gates of a campaign (or a space), for the Creative Director and the CMO: one to five levels in
// order, each with a label and the least role that signs it, and the gates turned on. The DLP gate cannot be turned
// off. A level that names one person keeps that person; the API sets one. "Back to the default" drops the override.

const MAX_LEVELS = 5;
const SIGNER_ROLES: Role[] = ["member", "team_lead", "creative_director", "cmo"];

type Source = "campaign" | "space" | "default";

function keyOf(label: string, taken: Set<string>): string {
  const base =
    label
      .toLowerCase()
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 32) || "level";
  let key = /^[a-z0-9]/.test(base) ? base : `l_${base}`;
  for (let n = 2; taken.has(key); n++) key = `${base}_${n}`;
  return key;
}

export function ReviewConfigEditor({
  url,
  config,
  onSaved,
  scope = "campaign",
}: {
  url: string;
  config: { chain: Level[]; gates: string[]; source: { chain: Source; gates: Source } };
  onSaved: () => unknown;
  scope?: "campaign" | "space";
}) {
  const t = useT();
  const id = useId();
  const [chain, setChain] = useState<Level[]>(config.chain);
  const [gates, setGates] = useState<string[]>(config.gates);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  async function save(body: { chain?: Level[] | null; gates?: string[] | null }) {
    setBusy(true);
    setNotice("");
    try {
      const out = await api<{ config: { chain: Level[]; gates: string[] } }>(url, { method: "PUT", body });
      setChain(out.config.chain);
      setGates(out.config.gates);
      setNotice(t("review.saved"));
      await onSaved();
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const setLevel = (i: number, change: Partial<Level>) => setChain((c) => c.map((l, j) => (j === i ? { ...l, ...change } : l)));
  const add = () =>
    setChain((c) => {
      const label = t("review.newLevel");
      return [...c, { key: keyOf(label, new Set(c.map((l) => l.key))), label, minRole: "team_lead" }];
    });
  const own = (s: Source) => s === scope;

  return (
    <details className="rounded-xl border border-line bg-panel">
      <summary className="flex min-h-12 cursor-pointer items-center px-3.5 text-sm font-semibold">{t("review.title")}</summary>
      <div className="flex flex-col gap-4 px-3.5 pb-3.5">
        <section aria-labelledby={`${id}-chain`} className="flex flex-col gap-2">
          <h3 id={`${id}-chain`} className="m-0 text-[13px] font-semibold">
            {t("review.chain", { source: t(`review.source.${config.source.chain}`) })}
          </h3>
          <ol className="m-0 flex list-decimal flex-col gap-2 pl-5">
            {chain.map((l, i) => (
              <li key={l.key} className="text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <label className="sr-only" htmlFor={`${id}-label-${i}`}>
                    {t("review.label")}
                  </label>
                  <input
                    id={`${id}-label-${i}`}
                    value={l.label}
                    maxLength={60}
                    onChange={(e) => setLevel(i, { label: e.target.value })}
                    className="min-w-0 flex-1 rounded-md border border-line bg-field px-2 py-1.5 text-sm"
                  />
                  {l.assignee ? (
                    <span className="text-xs text-ink-3">{t("review.named")}</span>
                  ) : (
                    <>
                      <label className="sr-only" htmlFor={`${id}-role-${i}`}>
                        {t("review.minRole")}
                      </label>
                      <select
                        id={`${id}-role-${i}`}
                        value={l.minRole ?? "team_lead"}
                        onChange={(e) => setLevel(i, { minRole: e.target.value as Role })}
                        className="rounded-md border border-line bg-field px-2 py-1.5 text-sm"
                      >
                        {SIGNER_ROLES.map((r) => (
                          <option key={r} value={r}>
                            {levelLabel(t, r, r)}
                          </option>
                        ))}
                      </select>
                    </>
                  )}
                  <Button disabled={chain.length <= 1} onClick={() => setChain((c) => c.filter((_, j) => j !== i))}>
                    {t("review.remove")}
                  </Button>
                </div>
              </li>
            ))}
          </ol>
          <div className="flex flex-wrap gap-2">
            <Button disabled={chain.length >= MAX_LEVELS} onClick={add}>
              {t("review.addLevel")}
            </Button>
            <Button variant="primary" disabled={busy || chain.some((l) => !l.label.trim())} onClick={() => void save({ chain: chain.map((l) => ({ ...l, label: l.label.trim() })) })}>
              {t("review.saveChain")}
            </Button>
            {own(config.source.chain) && (
              <Button disabled={busy} onClick={() => void save({ chain: null })}>
                {t("review.reset")}
              </Button>
            )}
          </div>
        </section>

        <section aria-labelledby={`${id}-gates`} className="flex flex-col gap-2">
          <h3 id={`${id}-gates`} className="m-0 text-[13px] font-semibold">
            {t("review.gates", { source: t(`review.source.${config.source.gates}`) })}
          </h3>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {GATE_CATALOGUE.map((g) => (
              <li key={g.key}>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={g.key === "dlp" || gates.includes(g.key)}
                    disabled={g.key === "dlp"}
                    onChange={(e) => setGates((cur) => (e.target.checked ? [...cur, g.key] : cur.filter((k) => k !== g.key)))}
                  />
                  {gateLabel(t, g.key, g.label)}
                  {g.kind === "judgement" && <span className="text-xs text-ink-3">{t("review.judged")}</span>}
                </label>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setGates((cur) => [...new Set([...cur, ...PROPOSAL_GATES])])}>{t("review.allProposal")}</Button>
            <Button variant="primary" disabled={busy} onClick={() => void save({ gates })}>
              {t("review.saveGates")}
            </Button>
            {own(config.source.gates) && (
              <Button disabled={busy} onClick={() => void save({ gates: null })}>
                {t("review.reset")}
              </Button>
            )}
          </div>
        </section>
        {notice && (
          <p role="status" className="m-0 text-[13px] text-ink-2">
            {notice}
          </p>
        )}
      </div>
    </details>
  );
}
