"use client";

import Link from "next/link";
import { useId, useState } from "react";
import { api } from "../create/api";
import { AgentAvatar } from "../ui/AgentMark";
import { Button, buttonClass } from "../ui/Button";
import { useT } from "../ui/PrefsProvider";
import { formatLabel, gateLabel, tierLabel } from "./labels";
import { TIERS, atLeast, signoffSummary, useCampaign, useThread } from "./useThread";

// The sign-off of one campaign, made for a phone (390 px): the live versions, the seven gates, the three levels in
// order with who signed each, and the viewer's own signature when it is their turn. A request for changes needs a
// reason, which goes back to the thread.

export function ApproveScreen({ campaign }: { campaign: string }) {
  const t = useT();
  const id = useId();
  const { changed } = useThread(campaign);
  const { data, review, error, reload } = useCampaign(campaign, changed);
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [done, setDone] = useState<"approved" | "changes_requested" | null>(null);

  if (!data || !review) {
    return (
      <p role={error ? "alert" : "status"} className="m-0 p-6 text-ink-2">
        {error || t("desk.loading")}
      </p>
    );
  }
  const s = review.signoff;
  const summary = signoffSummary(review);
  const passed = review.gates.filter((g) => g.passed).length;
  const canDlp = atLeast(review.role, "team_lead");

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setNotice("");
    try {
      await fn();
      await reload();
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const decide = (decision: "approved" | "changes_requested") =>
    act(async () => {
      await api(`/api/campaigns/${campaign}/review`, { method: "POST", body: { decision, ...(note.trim() ? { note: note.trim() } : {}) } });
      setDone(decision);
      setAsking(false);
    });

  return (
    <div className="mx-auto flex w-full max-w-[430px] flex-col gap-5 px-4 py-5">
      <div className="flex gap-3">
        <AgentAvatar agent="producer" />
        <div className="min-w-0">
          <h1 className="m-0 text-lg font-semibold leading-snug">{data.campaign.title}</h1>
          <p className="m-0 mt-1 text-sm text-ink-2">
            {s.status === "approved" ? t("approve.allSigned") : s.status === "returned" ? t("approve.returned") : t("approve.lead", { passed, total: review.gates.length, signed: s.signed.length })}
          </p>
        </div>
      </div>

      <section aria-labelledby={`${id}-heads`}>
        <h2 id={`${id}-heads`} className="m-0 mb-2 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3">
          {t("approve.versions")}
        </h2>
        {review.heads.length === 0 ? (
          <p className="m-0 text-sm text-ink-2">{t("approve.noVersions")}</p>
        ) : (
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {review.heads.map((h) => (
              <li key={h.id} className="rounded-md border border-line-2 px-2 py-1 font-mono text-xs">
                {formatLabel(t, h.format)} v{h.version}
              </li>
            ))}
          </ul>
        )}
      </section>

      <details className="rounded-xl border border-line bg-panel">
        <summary className={`flex min-h-12 cursor-pointer items-center gap-2 px-3.5 text-sm font-semibold ${review.gatesPassed ? "text-ok" : "text-warn"}`}>
          {t("approve.gates", { passed, total: review.gates.length })}
        </summary>
        <ul className="m-0 flex list-none flex-col gap-2 px-3.5 pb-3.5 pt-0">
          {review.gates.map((g) => (
            <li key={g.key} className="text-[13px]">
              <span className={g.passed ? "text-ok" : "text-bad"}>{g.passed ? t("approve.pass") : t("approve.fail")}</span> {gateLabel(t, g.key, g.label)}
              {g.detail && <span className="block text-xs text-ink-3">{g.detail}</span>}
            </li>
          ))}
        </ul>
      </details>

      <section aria-labelledby={`${id}-signers`}>
        <h2 id={`${id}-signers`} className="m-0 mb-2 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3">
          {t("approve.signers")}
        </h2>
        <ol className="m-0 flex list-none flex-col gap-0 rounded-xl border border-line bg-panel p-0">
          {TIERS.map((tier) => {
            const sig = s.signed.find((x) => x.tier === tier);
            const mine = sig && sig.actorId === review.me;
            const state = sig
              ? sig.decision === "approved"
                ? t("approve.signedBy", { name: mine ? t("thread.you") : (review.names[sig.actorId] ?? sig.actorId) })
                : t("approve.changesBy", { name: mine ? t("thread.you") : (review.names[sig.actorId] ?? sig.actorId) })
              : s.next === tier && s.status === "open"
                ? summary?.canSign
                  ? t("approve.yourTurn")
                  : t("approve.waiting")
                : t("approve.later");
            return (
              <li key={tier} className="flex min-h-12 items-center gap-3 border-b border-line px-3.5 py-2 last:border-b-0">
                <span
                  aria-hidden
                  className={`h-2.5 w-2.5 flex-none rounded-full ${sig ? (sig.decision === "approved" ? "bg-ok" : "bg-bad") : s.next === tier ? "bg-signal" : "border border-line-2"}`}
                />
                <span className="flex-1 text-sm font-semibold">{tierLabel(t, tier)}</span>
                <span className="text-right text-xs text-ink-2">{state}</span>
              </li>
            );
          })}
        </ol>
        {s.reason && <p className="m-0 mt-2 text-xs text-ink-3">{s.reason}</p>}
      </section>

      {done && (
        <p role="status" className="m-0 rounded-xl border border-line bg-panel-2 p-3.5 text-sm">
          {done === "approved" ? t("approve.doneApproved") : t("approve.doneChanges")}
        </p>
      )}

      {summary?.canSign && s.next && !done && (
        <section aria-labelledby={`${id}-mine`} className="flex flex-col gap-2.5">
          <h2 id={`${id}-mine`} className="m-0 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3">
            {t("approve.yours", { tier: tierLabel(t, s.next) })}
          </h2>
          {!review.gatesPassed && <p className="m-0 text-[13px] text-warn">{t("approve.gatesFirst")}</p>}
          {!asking ? (
            <>
              <Button variant="primary" disabled={busy || !review.gatesPassed} onClick={() => void decide("approved")} className="h-12 w-full justify-center text-[15px]">
                {s.next === "cmo" ? t("approve.approvePublish") : t("approve.approve")}
              </Button>
              <Button disabled={busy} onClick={() => setAsking(true)} className="h-12 w-full justify-center text-[15px]">
                {t("approve.requestChanges")}
              </Button>
            </>
          ) : (
            <form
              className="flex flex-col gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void decide("changes_requested");
              }}
            >
              <label htmlFor={`${id}-note`} className="text-sm font-semibold">
                {t("approve.what")}
              </label>
              <textarea id={`${id}-note`} rows={3} required maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} className="rounded-lg border border-line bg-field p-3 text-sm" />
              <Button type="submit" variant="danger" disabled={busy || !note.trim()} className="h-12 w-full justify-center">
                {t("approve.sendChanges")}
              </Button>
              <Button onClick={() => setAsking(false)} className="h-12 w-full justify-center">
                {t("action.cancel")}
              </Button>
            </form>
          )}
        </section>
      )}

      {canDlp && (
        <Button disabled={busy} onClick={() => void act(() => api(`/api/campaigns/${campaign}/review/dlp`, { method: "POST" }))} className="h-12 w-full justify-center">
          {t("approve.dlp")}
        </Button>
      )}
      {notice && (
        <p role="alert" className="m-0 text-[13px] text-bad">
          {notice}
        </p>
      )}
      <Link href={`/create/${campaign}`} className={buttonClass("quiet", "md", "h-12 w-full justify-center")}>
        {t("approve.back")}
      </Link>
    </div>
  );
}
