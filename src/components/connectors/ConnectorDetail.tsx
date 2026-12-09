"use client";

import { useState, type FormEvent } from "react";
import { api } from "@/components/create/api";
import { Button, buttonClass } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { Switch } from "@/components/ui/Switch";
import type { CrewReapplied } from "@/lib/connectors/crew-sync";
import type { Approval } from "@/lib/connectors/governance";
import type { ConnectorView, RecentCall } from "@/lib/connectors/overview";
import { connectorById, REGIONS } from "@/lib/connectors/registry";
import type { MessageKey } from "@/lib/i18n";
import { crewNote, field, STATUS, statusKey, usd } from "./shared";

// The selected connector: its contract terms and approvals, the brand spaces it is on for, the month's spend, its
// recent calls with what the DLP policy did, a test call and its key. The key's value is typed here and sent once;
// the server never sends it back.

type ApprovalKind = "it" | "legal" | "region";
const APPROVALS: { kind: ApprovalKind; field: "itApproval" | "legalApproval" | "regionApproval"; key: MessageKey }[] = [
  { kind: "it", field: "itApproval", key: "conn.approval.it" },
  { kind: "legal", field: "legalApproval", key: "conn.approval.legal" },
  { kind: "region", field: "regionApproval", key: "conn.approval.region" },
];

const day = (iso: string) => iso.slice(0, 10);
const time = (iso: string) => new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });

export function ConnectorDetail({ c, space, hubUrl, reload }: { c: ConnectorView; space: string; hubUrl: string; reload: () => Promise<void> }) {
  const t = useT();
  const reg = connectorById(c.id)!;
  const g = c.governance;
  const [message, setMessage] = useState<{ text: string; bad: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [terms, setTerms] = useState({
    region: g.region ?? reg.region,
    retainsPrompts: g.retainsPrompts ?? "",
    trainsOnData: g.trainsOnData ?? "",
    ipIndemnity: g.ipIndemnity ?? "",
    reviewBy: g.reviewBy ?? "",
    monthlyCapUsd: g.monthlyCapUsd === null ? "" : String(g.monthlyCapUsd),
  });

  async function act(run: () => Promise<unknown>, done: MessageKey) {
    setBusy(true);
    setMessage(null);
    try {
      const out = (await run()) as { crew?: CrewReapplied } | null;
      const note = crewNote(t, out?.crew);
      setMessage({ text: [t(done), note?.text].filter(Boolean).join(" "), bad: !!note?.bad });
      await reload();
    } catch (e) {
      setMessage({ text: (e as Error).message, bad: true });
    } finally {
      setBusy(false);
    }
  }
  const patch = (body: Record<string, unknown>, done: MessageKey) => act(() => api(`/api/connectors/${c.id}`, { method: "PATCH", body }), done);

  function saveTerms(e: FormEvent) {
    e.preventDefault();
    const cap = terms.monthlyCapUsd.trim();
    void patch(
      {
        region: terms.region,
        retainsPrompts: terms.retainsPrompts.trim() || null,
        trainsOnData: terms.trainsOnData.trim() || null,
        ipIndemnity: terms.ipIndemnity.trim() || null,
        reviewBy: terms.reviewBy || null,
        monthlyCapUsd: cap === "" ? null : Number(cap),
      },
      "conn.saved",
    );
  }

  const cap = g.monthlyCapUsd;
  const pct = cap ? Math.min(100, Math.round((c.spentUsd / cap) * 100)) : 0;
  const approvals = APPROVALS.filter((a) => a.kind !== "region" || reg.regionGate);

  return (
    <aside aria-label={t("conn.selected")} className="flex flex-col gap-4 self-start rounded-[14px] border border-line bg-panel p-4 lg:sticky lg:top-4">
      <div className="flex items-start gap-3">
        <span aria-hidden className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] bg-panel-2 font-mono text-xs font-semibold">
          {reg.mark}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="m-0 text-lg font-semibold">{reg.name}</h2>
          <p className="m-0 text-xs text-ink-2">{t(reg.route === "hub" ? "conn.route.hub" : "conn.route.adapter")}</p>
        </div>
        <Chip tone={STATUS[c.status].tone} dot>
          {t(statusKey(c))}
        </Chip>
      </div>

      <form onSubmit={saveTerms} className="flex flex-col gap-2.5" aria-labelledby={`terms-${c.id}`}>
        <h3 id={`terms-${c.id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
          {t("conn.terms")}
        </h3>
        <label className="flex flex-col gap-1 text-xs text-ink-2">
          {t("conn.region")}
          <select value={terms.region} onChange={(e) => setTerms({ ...terms, region: e.target.value as typeof terms.region })} className={field}>
            {REGIONS.map((r) => (
              <option key={r} value={r}>
                {t(`conn.region.${r}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
        {(
          [
            ["retainsPrompts", "conn.retains"],
            ["trainsOnData", "conn.trains"],
            ["ipIndemnity", "conn.indemnity"],
          ] as const
        ).map(([k, label]) => (
          <label key={k} className="flex flex-col gap-1 text-xs text-ink-2">
            {t(label)}
            <input value={terms[k]} onChange={(e) => setTerms({ ...terms, [k]: e.target.value })} maxLength={400} placeholder={t("conn.notRecorded")} className={field} />
          </label>
        ))}
        <div className="grid grid-cols-2 gap-2.5">
          <label className="flex flex-col gap-1 text-xs text-ink-2">
            {t("conn.reviewBy")}
            <input type="date" value={terms.reviewBy} onChange={(e) => setTerms({ ...terms, reviewBy: e.target.value })} className={field} />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-2">
            {t("conn.cap")}
            <input type="number" min={0} step={1} inputMode="numeric" value={terms.monthlyCapUsd} onChange={(e) => setTerms({ ...terms, monthlyCapUsd: e.target.value })} placeholder={t("conn.noCap")} className={field} />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={busy} className="min-h-11">
            {t("conn.saveTerms")}
          </Button>
          <a href={reg.terms} target="_blank" rel="noreferrer noopener" className="inline-flex min-h-11 items-center text-xs">
            {t("conn.providerTerms")}
          </a>
        </div>
      </form>

      <section aria-labelledby={`appr-${c.id}`} className="flex flex-col gap-2">
        <h3 id={`appr-${c.id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
          {t("conn.approvals")}
        </h3>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {approvals.map((a) => {
            const got = g[a.field] as Approval | null;
            return (
              <li key={a.kind} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                <span>
                  <span className="font-medium">{t(a.key)}</span>{" "}
                  <span className={got ? "text-ok" : "text-warn"}>{got ? t("conn.approvedBy", { by: got.by, at: day(got.at) }) : t("conn.notApproved")}</span>
                </span>
                {got ? (
                  <Button variant="quiet" disabled={busy} className="min-h-11" onClick={() => void patch({ revoke: a.kind }, "conn.saved")}>
                    {t("conn.revoke")}
                  </Button>
                ) : (
                  <Button disabled={busy} className="min-h-11" onClick={() => void patch({ approve: a.kind }, "conn.saved")}>
                    {t("conn.approve")}
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
        {reg.regionGate && <p className="m-0 text-xs text-warn">{t("conn.regionGate")}</p>}
        <div>
          <Switch checked={!g.disabled} onChange={(on) => void patch({ disabled: !on }, "conn.saved")} label={t(g.disabled ? "conn.switchedOff" : "conn.switchedOn")} />
        </div>
      </section>

      <section aria-labelledby={`spaces-${c.id}`} className="flex flex-col gap-2">
        <h3 id={`spaces-${c.id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
          {t("conn.spaces")}
        </h3>
        {c.spaces.length === 0 ? (
          <p className="m-0 text-sm text-ink-2">{t("conn.noSpaces")}</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {c.spaces.map((s) => (
              <li key={s.slug} className="flex items-center justify-between gap-2 text-sm">
                <span>{s.name}</span>
                <Switch
                  checked={s.enabled}
                  onChange={(on) => void act(() => api(`/api/connectors/${c.id}/spaces`, { method: "PUT", body: { space: s.slug, enabled: on } }), "conn.saved")}
                  label={t(s.enabled ? "conn.on" : "conn.off")}
                />
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby={`spend-${c.id}`} className="flex flex-col gap-1.5">
        <h3 id={`spend-${c.id}`} className="m-0 flex justify-between text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
          {t("conn.thisMonth")}
          <span className="font-mono normal-case tracking-normal text-ink">{cap ? `${usd(c.spentUsd)} / ${usd(cap)}` : usd(c.spentUsd)}</span>
        </h3>
        {cap ? (
          <span aria-hidden className="h-2 rounded-full bg-panel-2">
            <span className={`block h-2 rounded-full ${pct >= 100 ? "bg-bad" : pct >= 80 ? "bg-warn" : "bg-signal"}`} style={{ width: `${pct}%` }} />
          </span>
        ) : null}
        <p className="m-0 text-xs text-ink-2">{t("conn.callsThisMonth", { n: c.calls })}</p>
      </section>

      <RecentCalls calls={c.recent} id={c.id} />

      {reg.route === "adapter" ? (
        <>
          <TestCall c={c} space={space} reload={reload} />
          <KeyForm c={c} reload={reload} />
        </>
      ) : (
        <section aria-labelledby={`hub-${c.id}`} className="flex flex-col gap-2">
          <h3 id={`hub-${c.id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
            {t("conn.hubAccount")}
          </h3>
          <p className="m-0 text-sm text-ink-2">
            {c.hub?.models.length ? t("conn.hubRuns", { n: c.hub.models.length, accounts: c.hub.accounts }) : t("conn.hubNone")}
          </p>
          {c.hub && c.hub.models.length > 0 && (
            <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
              {c.hub.models.map((m) => (
                <li key={m}>
                  <Chip mono>{m}</Chip>
                </li>
              ))}
            </ul>
          )}
          <a href={hubUrl} target="_blank" rel="noreferrer noopener" className={buttonClass("ghost", "md", "min-h-11 self-start")}>
            {t("conn.openHub")}
          </a>
          {c.hub && c.hub.models.length > 0 && <TestCall c={c} space={space} reload={reload} />}
        </section>
      )}

      <p role="status" aria-live="polite" className={`m-0 min-h-5 text-sm ${message?.bad ? "text-bad" : "text-ink-2"}`}>
        {message?.text}
      </p>
    </aside>
  );
}

function dlpOf(r: RecentCall): { key: MessageKey; tone: string; n?: number } {
  if (r.blocked) return { key: "conn.dlp.blocked", tone: "text-bad" };
  if (r.masked > 0) return { key: "conn.dlp.masked", tone: "text-warn", n: r.masked };
  return { key: "conn.dlp.clean", tone: "text-ok" };
}

function RecentCalls({ calls, id }: { calls: RecentCall[]; id: string }) {
  const t = useT();
  return (
    <section aria-labelledby={`calls-${id}`} className="flex flex-col gap-2">
      <h3 id={`calls-${id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
        {t("conn.recent")}
      </h3>
      {calls.length === 0 ? (
        <p className="m-0 text-sm text-ink-2">{t("conn.noCalls")}</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {calls.map((r) => {
            const d = dlpOf(r);
            return (
              <li key={r.id} className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-2 text-xs">
                <span className="font-mono text-ink-3">{time(r.at)}</span>
                <span className="min-w-0">
                  <span className="block truncate text-ink">{r.excerpt ?? r.model}</span>
                  <span className="block truncate text-ink-3">
                    {t(`conn.call.${r.status}` as MessageKey)}
                    {r.fallbackFrom ? `, ${t("conn.fellBack", { from: r.fallbackFrom })}` : ""}
                    {r.message && r.status !== "ok" && r.status !== "sandbox" ? `: ${r.message}` : ""}
                  </span>
                </span>
                <span className={`font-semibold ${d.tone}`}>{t(d.key, d.n === undefined ? undefined : { n: d.n })}</span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function TestCall({ c, space, reload }: { c: ConnectorView; space: string; reload: () => Promise<void> }) {
  const t = useT();
  const reg = connectorById(c.id)!;
  const models = reg.route === "adapter" ? reg.models : (c.hub?.models ?? []).map((m) => ({ id: m, label: m }));
  const [model, setModel] = useState(models[0]?.id ?? "");
  const [prompt, setPrompt] = useState("");
  const [out, setOut] = useState<{ text: string; ok: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setOut(null);
    try {
      const res = await api<{ status: string; mode: string; url: string | null; jobId: string | null; inspection: { findings: { count: number }[] } }>(`/api/connectors/${c.id}/test`, {
        method: "POST",
        body: { space, model, prompt },
      });
      const masked = res.inspection.findings.reduce((n, f) => n + f.count, 0);
      setOut({ ok: true, text: t(res.status === "pending" ? "conn.test.pending" : res.mode === "sandbox" ? "conn.test.sandbox" : "conn.test.ok", { masked }) });
      await reload();
      if (reg.route === "hub" && res.jobId) setOut(await languageAnswer(c.id, space, res.jobId, t));
    } catch (err) {
      setOut({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={run} aria-labelledby={`test-${c.id}`} className="flex flex-col gap-2">
      <h3 id={`test-${c.id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
        {t("conn.test")}
      </h3>
      {models.length > 1 && (
        <label className="flex flex-col gap-1 text-xs text-ink-2">
          {t("conn.model")}
          <select value={model} onChange={(e) => setModel(e.target.value)} className={field}>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="flex flex-col gap-1 text-xs text-ink-2">
        {t("conn.prompt")}
        <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={2} maxLength={4000} className={`${field} py-2`} />
      </label>
      <Button type="submit" disabled={busy || !prompt.trim() || !space} className="min-h-11 self-start">
        {t("conn.test.run")}
      </Button>
      {out && (
        <p role="status" className={`m-0 rounded-[10px] px-3 py-2 text-sm ${out.ok ? "bg-signal-soft text-signal-ink" : "bg-warn-soft text-warn"}`}>
          {out.text}
        </p>
      )}
    </form>
  );
}

async function languageAnswer(id: string, space: string, task: string, t: ReturnType<typeof useT>): Promise<{ text: string; ok: boolean }> {
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 3000));
    const res = await api<{ state: string; text?: string; message?: string }>(`/api/connectors/${id}/test?space=${encodeURIComponent(space)}&task=${encodeURIComponent(task)}`);
    if (res.state === "done") return { ok: true, text: res.text || t("conn.test.ok", { masked: 0 }) };
    if (res.state === "failed") return { ok: false, text: res.message ?? "" };
  }
  return { ok: false, text: t("conn.test.slow") };
}

function KeyForm({ c, reload }: { c: ConnectorView; reload: () => Promise<void> }) {
  const t = useT();
  const reg = connectorById(c.id)!;
  const keyFields = reg.route === "adapter" ? reg.keyFields : [];
  const [values, setValues] = useState<Record<string, string>>({});
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; bad: boolean } | null>(null);

  async function send(run: () => Promise<unknown>, done: MessageKey) {
    setBusy(true);
    setMessage(null);
    try {
      await run();
      setValues({});
      setOpen(false);
      setMessage({ text: t(done), bad: false });
      await reload();
    } catch (e) {
      setMessage({ text: (e as Error).message, bad: true });
    } finally {
      setBusy(false);
    }
  }

  function save(e: FormEvent) {
    e.preventDefault();
    void send(() => api(`/api/connectors/${c.id}/key`, { method: "PUT", body: { fields: values } }), c.key.present ? "conn.key.rotated" : "conn.key.added");
  }

  return (
    <section aria-labelledby={`key-${c.id}`} className="flex flex-col gap-2">
      <h3 id={`key-${c.id}`} className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
        {t("conn.key")}
      </h3>
      <p className="m-0 text-sm text-ink-2">
        {c.key.present
          ? t("conn.key.present", { by: c.key.addedBy ?? "", at: day(c.key.rotatedAt ?? c.key.addedAt ?? "") })
          : c.key.platform
            ? t("conn.key.platform")
            : t("conn.key.none")}
        {c.key.stale && <span className="text-warn"> {t("conn.key.stale")}</span>}
      </p>
      {open ? (
        <form onSubmit={save} className="flex flex-col gap-2" autoComplete="off">
          {keyFields.map((f) => (
            <label key={f.name} className="flex flex-col gap-1 text-xs text-ink-2">
              {f.label}
              <input
                type="password"
                autoComplete="off"
                spellCheck={false}
                required
                value={values[f.name] ?? ""}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
                className={`${field} font-mono`}
              />
            </label>
          ))}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={busy} className="min-h-11">
              {t(c.key.present ? "conn.key.rotate" : "conn.key.add")}
            </Button>
            <Button variant="quiet" disabled={busy} className="min-h-11" onClick={() => setOpen(false)}>
              {t("conn.cancel")}
            </Button>
          </div>
          <p className="m-0 text-xs text-ink-3">{t("conn.key.sealed")}</p>
        </form>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button variant={c.key.present ? "ghost" : "primary"} className="min-h-11" onClick={() => setOpen(true)}>
            {t(c.key.present ? "conn.key.rotate" : "conn.key.add")}
          </Button>
          {c.key.present && (
            <Button
              variant="danger"
              disabled={busy}
              className="min-h-11"
              onClick={() => {
                if (window.confirm(t("conn.key.confirmRemove", { name: reg.name }))) void send(() => api(`/api/connectors/${c.id}/key`, { method: "DELETE" }), "conn.key.removed");
              }}
            >
              {t("conn.key.remove")}
            </Button>
          )}
        </div>
      )}
      {message && (
        <p role="status" className={`m-0 text-sm ${message.bad ? "text-bad" : "text-ink-2"}`}>
          {message.text}
        </p>
      )}
    </section>
  );
}
