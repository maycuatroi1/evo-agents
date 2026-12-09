"use client";

import Link from "next/link";
import { useId, useState } from "react";
import { CONNECTORS } from "@/lib/ai/catalog";
import type { FormatKey } from "@/lib/create/flow";
import { agentById, type AgentId } from "@/lib/design/agents";
import type { Inspection } from "@/lib/dlp-kinds";
import { maskDiff, type Waiting } from "@/lib/thread/timeline";
import { AgentAvatar } from "../ui/AgentMark";
import { Button, buttonClass } from "../ui/Button";
import { useT } from "../ui/PrefsProvider";
import { WaitingCard } from "../ui/WaitingCard";
import { kindLabel, levelLabel } from "./labels";

// The cards where the thread waits on the person: the 28/35 gate, a prompt the DLP policy blocked, the crew's final
// approval, the next signature, and each prompt the person wrote, checked by Compliance before it leaves.

export function GateCard({
  w,
  canEdit,
  onRescore,
  onResume,
  onCancel,
}: {
  w: Extract<Waiting, { kind: "gate" }>;
  canEdit: boolean;
  onRescore: () => void;
  onResume: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  const passed = w.total !== null && w.total >= w.passMark;
  return (
    <WaitingCard
      tone={passed ? "signal" : "warn"}
      actions={
        canEdit && (
          <>
            {!passed && (
              <Button variant="primary" onClick={onRescore}>
                {t("gate.rescore")}
              </Button>
            )}
            {w.interruptId && passed && (
              <Button variant="primary" onClick={onResume}>
                {t("gate.resume")}
              </Button>
            )}
            {w.interruptId && <Button onClick={onCancel}>{t("crew.stopRun")}</Button>}
          </>
        )
      }
    >
      {w.total === null
        ? t("gate.unscored", { mark: w.passMark, max: w.maxScore })
        : passed
          ? t("gate.passed", { total: w.total, max: w.maxScore })
          : t("gate.under", { total: w.total, max: w.maxScore, mark: w.passMark, short: w.passMark - w.total })}
    </WaitingCard>
  );
}

export function AngleApprovalCard({ w, busy, onApprove }: { w: Extract<Waiting, { kind: "angle_approval" }>; busy: boolean; onApprove: () => void }) {
  const t = useT();
  return (
    <WaitingCard
      tone="signal"
      actions={
        w.canSign && (
          <Button variant="primary" disabled={busy} onClick={onApprove}>
            {t("angle.approval.approve")}
          </Button>
        )
      }
    >
      {t(w.canSign ? "angle.approval.wait" : "angle.approval.waitOther", { total: w.total, version: w.version })}
    </WaitingCard>
  );
}

export function ConfirmSpendCard({ w, titles, canEdit, onGo, onCancel }: { w: Extract<Waiting, { kind: "confirm_spend" }>; titles: Record<string, string>; canEdit: boolean; onGo: () => void; onCancel: () => void }) {
  const t = useT();
  return (
    <WaitingCard
      title={t("confirm.title")}
      tone="signal"
      actions={
        canEdit && (
          <>
            <Button variant="primary" onClick={onGo}>
              {t("confirm.go")}
            </Button>
            <Button onClick={onCancel}>{t("crew.stopRun")}</Button>
          </>
        )
      }
    >
      {w.tasks.length > 0 && <p className="m-0">{w.tasks.map((k) => titles[k] ?? k).join(", ")}</p>}
      {w.message && <p className="mb-0 mt-2 font-mono text-xs text-ink-2">{w.message}</p>}
    </WaitingCard>
  );
}

export function DlpBlockCard({ w, titles, canEdit, onRetry, onCancel }: { w: Extract<Waiting, { kind: "dlp_block" }>; titles: Record<string, string>; canEdit: boolean; onRetry: () => void; onCancel: () => void }) {
  const t = useT();
  return (
    <WaitingCard
      title={t("dlp.blockedTitle")}
      actions={
        canEdit && (
          <>
            <Button variant="primary" onClick={onRetry}>
              {t("dlp.retry")}
            </Button>
            <Button onClick={onCancel}>{t("crew.stopRun")}</Button>
          </>
        )
      }
    >
      <p className="m-0">{t("dlp.blockedBody")}</p>
      {w.tasks.length > 0 && (
        <ul className="mb-0 mt-2 pl-5 text-[13px]">
          {w.tasks.map((k) => (
            <li key={k}>{titles[k] ?? k}</li>
          ))}
        </ul>
      )}
      {w.message && <p className="mb-0 mt-2 font-mono text-xs text-ink-2">{w.message}</p>}
    </WaitingCard>
  );
}

export function ApprovalCard({
  w,
  titles,
  approveHref,
  canEdit,
  onSendBack,
}: {
  w: Extract<Waiting, { kind: "approval" }>;
  titles: Record<string, string>;
  approveHref: string;
  canEdit: boolean;
  onSendBack: (redo: string[], note: string) => Promise<void>;
}) {
  const t = useT();
  const id = useId();
  const [back, setBack] = useState(false);
  const [redo, setRedo] = useState<string[]>([]);
  const [note, setNote] = useState("");
  return (
    <WaitingCard
      tone="signal"
      actions={
        <>
          <Link href={approveHref} className={buttonClass("primary")}>
            {t("approval.open")}
          </Link>
          {canEdit && !back && <Button onClick={() => setBack(true)}>{t("approval.sendBack")}</Button>}
        </>
      }
    >
      <p className="m-0">{t("approval.body")}</p>
      {back && (
        <form
          className="mt-3 flex flex-col gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            await onSendBack(redo, note.trim());
            setBack(false);
          }}
        >
          <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
            <legend className="mb-1 text-[13px] font-semibold">{t("approval.redo")}</legend>
            {w.tasks.map((k) => (
              <label key={k} className="flex min-h-11 items-center gap-2 text-[13px]">
                <input type="checkbox" className="h-4 w-4" checked={redo.includes(k)} onChange={(e) => setRedo(e.target.checked ? [...redo, k] : redo.filter((x) => x !== k))} />
                {titles[k] ?? k}
              </label>
            ))}
          </fieldset>
          <label htmlFor={`${id}-note`} className="text-[13px] font-semibold">
            {t("approval.why")}
          </label>
          <input id={`${id}-note`} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-3 text-sm" />
          <div className="flex gap-2">
            <Button type="submit" variant="primary" disabled={redo.length === 0}>
              {t("approval.sendBackConfirm")}
            </Button>
            <Button onClick={() => setBack(false)}>{t("action.cancel")}</Button>
          </div>
        </form>
      )}
    </WaitingCard>
  );
}

export function SignoffCard({ w, href }: { w: Extract<Waiting, { kind: "signoff" }>; href: string }) {
  const t = useT();
  return (
    <WaitingCard
      tone="signal"
      title={w.canSign ? t("signoff.yours", { tier: levelLabel(t, w.next, w.label) }) : t("signoff.waitingFor", { tier: levelLabel(t, w.next, w.label) })}
      actions={
        <Link href={href} className={buttonClass(w.canSign ? "primary" : "ghost")}>
          {w.canSign ? t("signoff.sign") : t("signoff.view")}
        </Link>
      }
    >
      {w.canSign ? t("signoff.bodyYours") : t("signoff.bodyOther", { tier: levelLabel(t, w.next, w.label) })}
    </WaitingCard>
  );
}

export interface Draft {
  id: string;
  text: string;
  agent: AgentId;
  target: string;
  state: "checking" | "ready" | "blocked" | "sending" | "sent" | "dropped" | "error";
  inspection: Inspection | null;
  result: { kind: "task"; task: { task_id: number; state: string } } | { kind: "generation"; generation: { mode: string; text: string; url: string | null } } | null;
  ref: string | null;
  error: string | null;
  used: boolean;
  /** The format tab the prompt was written on: the deliverable it is for. */
  format: FormatKey | null;
}

/** One prompt the person wrote, as Compliance checked it: what it masks, word by word, and the choice to send it. */
export function SendCard({
  d,
  by,
  canUse,
  onTarget,
  onSend,
  onDrop,
  onDropDetails,
  onUse,
}: {
  d: Draft;
  by: string | null;
  canUse: boolean;
  onTarget: (target: string) => void;
  onSend: () => void;
  onDrop: () => void;
  onDropDetails: () => void;
  onUse: () => void;
}) {
  const t = useT();
  const id = useId();
  const i = d.inspection;
  const masked = i ? i.findings.reduce((n, f) => n + f.count, 0) : 0;
  const pending = d.state === "ready" || d.state === "sending";
  const header =
    d.state === "checking"
      ? t("send.checking")
      : d.state === "blocked"
        ? t("send.blocked")
        : d.state === "sent"
          ? t("send.sentHeader", { n: masked })
          : d.state === "dropped"
            ? t("send.dropped")
            : masked
              ? t("send.waiting", { n: masked })
              : t("send.waitingClean");
  return (
    <div className="flex gap-3">
      <AgentAvatar agent="compliance" />
      <div role="region" aria-label={t("send.region")} className={`min-w-0 flex-1 rounded-xl border p-3.5 ${d.state === "blocked" ? "border-bad" : "border-line"} bg-panel`}
        style={pending ? { borderColor: "var(--a-comp)" } : undefined}
      >
        <div className="flex flex-wrap items-baseline gap-2">
          <strong className="text-[13px]">{agentById("compliance").name}</strong>
          <span className="font-mono text-[11px] uppercase tracking-[.08em] text-ink-3">{header}</span>
        </div>
        {i && (
          <p className="mb-0 mt-2 whitespace-pre-wrap text-sm leading-relaxed">
            {maskDiff(d.text, i.blocked ? d.text : i.text).map((p, n) =>
              p.op === "same" ? (
                <span key={n}>{p.text}</span>
              ) : p.op === "del" ? (
                <del key={n} className="text-ink-3">
                  <span className="sr-only">{t("send.removed")} </span>
                  {p.text}
                </del>
              ) : (
                <ins key={n} className="rounded bg-warn-soft px-1 font-mono text-[12px] text-ink no-underline">
                  <span className="sr-only">{t("send.added")} </span>
                  {p.text}
                </ins>
              ),
            )}
          </p>
        )}
        {i && i.findings.length > 0 && (
          <ul className="mb-0 mt-2 flex flex-wrap gap-x-3 pl-0 text-xs text-ink-2">
            {i.findings.map((f) => (
              <li key={f.kind} className="list-none">
                {kindLabel(t, f.kind)}: {f.count}
              </li>
            ))}
          </ul>
        )}
        {i && <p className="mb-0 mt-2 text-xs text-ink-3">{i.mode === "off" ? t("send.policyOff") : i.blocked ? t("send.policyBlock") : t("send.policy")}</p>}
        {pending && (
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <label htmlFor={`${id}-to`} className="flex flex-col gap-1 text-xs text-ink-2">
              {t("send.to")}
              <select id={`${id}-to`} value={d.target} onChange={(e) => onTarget(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-2 text-sm text-ink sm:h-[38px]">
                <option value="hub">{t("send.hub", { agent: agentById(d.agent).name })}</option>
                {CONNECTORS.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
            <Button variant="primary" disabled={d.state === "sending"} onClick={onSend} className="h-11 sm:h-[38px]">
              {masked ? t("send.masked") : t("send.plain")}
            </Button>
            {masked > 0 && (
              <Button onClick={onDropDetails} className="h-11 sm:h-[38px]">
                {t("send.dropDetails")}
              </Button>
            )}
            <Button variant="quiet" onClick={onDrop} className="h-11 sm:h-[38px]">
              {t("send.drop")}
            </Button>
          </div>
        )}
        {d.state === "blocked" && (
          <div className="mt-3 flex gap-2">
            <Button onClick={onDrop}>{t("send.drop")}</Button>
          </div>
        )}
        {d.state === "sent" && by && <p className="mb-0 mt-2 font-mono text-xs text-ink-3">{t("send.sentBy", { name: by })}</p>}
        {d.result?.kind === "task" && <p className="mb-0 mt-2 text-[13px]">{t("send.task", { id: d.result.task.task_id, state: d.result.task.state })}</p>}
        {d.result?.kind === "generation" && (
          <div className="mt-3 rounded-[10px] border border-line bg-panel-2 p-3">
            <div className="font-mono text-[11px] uppercase text-ink-3">{d.result.generation.mode === "sandbox" ? t("send.sandbox") : t("send.output")}</div>
            <p className="mb-0 mt-1 whitespace-pre-wrap text-sm">{d.result.generation.text}</p>
            {d.result.generation.url && <p className="mb-0 mt-1 break-all font-mono text-xs text-ink-3">{d.result.generation.url}</p>}
            {canUse && (
              <Button size="sm" className="mt-2" disabled={d.used} onClick={onUse}>
                {d.used ? t("send.used") : t("send.use")}
              </Button>
            )}
          </div>
        )}
        {d.error && (
          <p role="alert" className="mb-0 mt-2 text-[13px] text-bad">
            {d.error}
          </p>
        )}
      </div>
    </div>
  );
}
