"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { angleStateOf, maySignAngle } from "@/lib/create/angle";
import { CREATE_STEPS, FORMATS, gateOf, sopOf, type FormatKey, type StepKey } from "@/lib/create/flow";
import type { Inspection } from "@/lib/dlp-kinds";
import { addressedAgent, agentForFormat, deskOf } from "@/lib/thread/desk-state";
import { dropMasked, resumeBody, taskFormat, waitingOf, type Answer } from "@/lib/thread/timeline";
import { ApiError, api } from "../create/api";
import { Button, buttonClass } from "../ui/Button";
import { Chip, type ChipTone } from "../ui/Chip";
import { AgentComposer } from "../ui/AgentComposer";
import { useT } from "../ui/PrefsProvider";
import { AgentEventsSwitch } from "../ui/Switch";
import { ThreadList, type ThreadGroup } from "../ui/ThreadList";
import { ArtifactPane, type ArtifactTab } from "./ArtifactPane";
import { ScoreEditor } from "./cards";
import { crewStatusLabel, formatLabel, sopLabel, stepLabel } from "./labels";
import { PANE_RAIL, PaneHandle, PaneRail, usePane } from "./PaneSplit";
import { ThreadLog } from "./ThreadLog";
import { atLeast, signoffSummary, useCampaign, useThread } from "./useThread";
import { AngleApprovalCard, ApprovalCard, ConfirmSpendCard, DlpBlockCard, GateCard, SendCard, SignoffCard, type Draft } from "./Waiting";

// One campaign as one thread: the log of its AG-UI stream in the middle, what waits on the person at its end, the
// composer under it, and the live artifact at the right. `execute` is the same thread opened on the production
// formats, with the artifact wide and the threads list folded away.

type Sent = { inspection: Inspection; result: NonNullable<Draft["result"]>; ref: string | null };

const CREW_TONE: Record<string, ChipTone> = { running: "signal", waiting: "warn", failed: "bad", stopped: "neutral", done: "ok", idle: "neutral" };

const TRACK = { locked: "desk.track.locked", current: "desk.track.current", done: "desk.track.done", next: "desk.track.next" } as const;

/** The C.R.E.A.T.E track of the header: each letter done, current or locked, named for a screen reader. */
function StepTrack({ current, angle, approved }: { current: StepKey | null; angle: number | null; approved: boolean }) {
  const t = useT();
  const at = current ? CREATE_STEPS.findIndex((s) => s.key === current) : -1;
  return (
    <ol aria-label={t("desk.track")} className="m-0 flex list-none items-center gap-1 p-0">
      {CREATE_STEPS.map((s, i) => {
        const locked = gateOf(s.key, angle, approved).locked;
        const state: keyof typeof TRACK = locked ? "locked" : i === at ? "current" : i < at ? "done" : "next";
        return (
          <li
            key={s.key}
            aria-current={state === "current" ? "step" : undefined}
            aria-label={t(TRACK[state], { step: stepLabel(t, s.key) })}
            className={`flex h-6 w-6 items-center justify-center rounded-md font-mono text-[11px] font-semibold ${
              state === "current" ? "bg-signal text-on-signal" : state === "done" ? "bg-signal-soft text-signal-ink" : state === "locked" ? "border border-dashed border-line-2 text-ink-3" : "border border-line text-ink-2"
            }`}
          >
            <span aria-hidden>{s.label[0]}</span>
          </li>
        );
      })}
    </ol>
  );
}

export function Desk({ campaign, mode, groups }: { campaign: string; mode: "desk" | "execute"; groups: ThreadGroup[] }) {
  const t = useT();
  const { view, live, changed } = useThread(campaign);
  const { data, review, error, reload } = useCampaign(campaign, changed);
  const [events, setEvents] = useState(false);
  const [scoring, setScoring] = useState(false);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<ArtifactTab | null>(null);
  // The artifact pane's width and fold, per mode: the Execute pane starts wider.
  const pane = usePane(mode === "execute" ? "ws.desk.pane.execute" : "ws.desk.pane", mode === "execute" ? 600 : 440);
  const counter = useRef(0);

  useEffect(() => {
    setEvents(localStorage.getItem("ws-events") === "1");
  }, []);
  const toggleEvents = (on: boolean) => {
    setEvents(on);
    localStorage.setItem("ws-events", on ? "1" : "0");
  };

  const sop = data ? sopOf(data.campaign.sop) : null;
  const formats: readonly FormatKey[] = sop?.formats ?? ["kv"];
  const angleRow = data?.steps.find((s) => s.step === "angle");
  const angleTotal = angleRow?.score ?? null;
  const anglePayload = angleRow?.payload ?? {};
  const chosen = typeof anglePayload.chosen === "string" ? anglePayload.chosen : null;
  const angle = angleStateOf(angleRow);
  const open = angle.approved;
  const desk = deskOf(view.state);
  const step = desk.step ?? view.phase;
  const role = review?.role ?? "viewer";
  const canEdit = atLeast(role, "member");
  const crew = view.state?.crew?.status ?? "idle";
  const interrupts = view.state?.interrupts ?? [];
  const titles = useMemo(() => Object.fromEntries(Object.values(view.state?.tasks ?? {}).map((x) => [x!.key, x!.title])), [view.state?.tasks]);
  const waiting = waitingOf({ state: view.state, angleTotal, step, signoff: signoffSummary(review), angle: { approved: angle.approved, version: angle.version, canSign: maySignAngle(role) } });
  const current: ArtifactTab = tab ?? (mode === "execute" && open ? { kind: "format", format: formats[0]! } : { kind: "step", step: step && step !== "translate" && step !== "execute" ? step : "angle" });
  const history = view.items.flatMap((it) => (it.kind === "tool" && it.name === "angle_score" && typeof (it.result as { total?: unknown })?.total === "number" ? [(it.result as { total: number }).total] : []));

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setNotice("");
    try {
      await fn();
      void reload();
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const approveAngle = () => act(() => api(`/api/campaigns/${campaign}/angle/approve`, { method: "POST", body: {} }));
  const saveAngle = (patch: Record<string, unknown>) => api(`/api/campaigns/${campaign}/steps/angle`, { method: "PUT", body: { payload: { ...anglePayload, ...patch } } });
  const answer = (id: string, a: Answer) => act(() => api(`/api/campaigns/${campaign}/thread/runs`, { method: "POST", body: { resume: resumeBody("", interrupts, id, a).resume } }));
  const crewAction = (action: "stop" | "resume") => act(() => api(`/api/campaigns/${campaign}/thread/crew`, { method: "POST", body: { action } }));
  const setAskFirst = (on: boolean) => act(() => api(`/api/campaigns/${campaign}/thread/crew`, { method: "POST", body: { action: "ask_first", on } }));
  const startCrew = () => act(() => api(`/api/campaigns/${campaign}/thread/runs`, { method: "POST", body: {} }));

  const patch = (id: string, p: Partial<Draft>) => setDrafts((all) => all.map((d) => (d.id === id ? { ...d, ...p } : d)));
  const formatOfTab = current.kind === "format" ? current.format : null;

  async function draft(text: string, agentHint?: Draft["agent"]) {
    if (!data?.campaign.hubProject) {
      setNotice(t("desk.noProject"));
      return;
    }
    const id = `d${++counter.current}`;
    const format = formatOfTab;
    const agent = addressedAgent(text, agentHint ?? (format ? agentForFormat(format) : "lead"));
    setDrafts((all) => [...all, { id, text, agent, target: "hub", state: "checking", inspection: null, result: null, ref: null, error: null, used: false, format }]);
    try {
      const inspection = await api<Inspection>(`/api/hub/projects/${encodeURIComponent(data.campaign.hubProject)}/dlp/inspect`, { method: "POST", body: { text } });
      patch(id, { inspection, state: inspection.blocked ? "blocked" : "ready" });
    } catch (e) {
      patch(id, { state: "error", error: (e as Error).message });
    }
  }

  async function send(d: Draft) {
    patch(d.id, { state: "sending", error: null });
    try {
      const out = await api<Sent>(`/api/campaigns/${campaign}/dispatch`, {
        method: "POST",
        body: { step: d.format ? "execute" : (step ?? "context"), target: d.target, text: d.text, ...(d.format ? { format: d.format } : {}) },
      });
      patch(d.id, { state: "sent", inspection: out.inspection, result: out.result, ref: out.ref });
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && e.body.inspection) patch(d.id, { state: "blocked", inspection: e.body.inspection as Inspection });
      else patch(d.id, { state: "ready", error: e instanceof ApiError && e.status === 423 ? t("desk.gated", { reason: e.message }) : (e as Error).message });
    }
  }

  async function versionFromDraft(d: Draft) {
    if (d.result?.kind !== "generation") return;
    const format = d.format ?? formats[0]!;
    await act(async () => {
      await api(`/api/campaigns/${campaign}/versions`, { method: "POST", body: { format, body: d.result!.kind === "generation" ? d.result!.generation.text : "", ...(d.ref ? { from: d.ref } : {}) } });
      patch(d.id, { used: true });
      setTab({ kind: "format", format });
    });
  }

  async function versionFromTask(key: string) {
    const task = view.state?.tasks?.[key];
    if (!task?.output) return;
    const format = taskFormat(task);
    await act(async () => {
      await api(`/api/campaigns/${campaign}/versions`, { method: "POST", body: { format, body: task.output, from: `task-${key}` } });
      setTab({ kind: "format", format });
    });
  }

  async function onSend(text: string) {
    const cmd = /^\/([\w-]+)\s*([\s\S]*)$/.exec(text);
    if (cmd?.[1] === "score") {
      setScoring(true);
      return;
    }
    if (cmd?.[1] === "brief") return draft(`@Lead ${cmd[2] ? `${cmd[2]}\n\n` : ""}${t("desk.briefAsk")}`, "lead");
    if (cmd?.[1] === "check-dlp") {
      if (cmd[2]?.trim()) return draft(cmd[2].trim());
      setNotice(t("desk.checkWhat"));
      return;
    }
    return draft(text);
  }

  if (!data) {
    return (
      <p role={error ? "alert" : "status"} className="m-0 p-6 text-ink-2">
        {error || t("desk.loading")}
      </p>
    );
  }

  const execute = mode === "execute";
  const crewButton =
    crew === "running" || crew === "waiting" ? (
      <Button size="sm" disabled={busy} onClick={() => crewAction("stop")}>
        {t("crew.stop")}
      </Button>
    ) : crew === "stopped" || crew === "failed" ? (
      <Button size="sm" disabled={busy} onClick={() => crewAction("resume")}>
        {t("crew.resume")}
      </Button>
    ) : (
      <Button size="sm" variant="primary" disabled={busy || !data.campaign.hubProject} onClick={startCrew}>
        {t("crew.start")}
      </Button>
    );

  return (
    <div
      style={{ ["--pane" as string]: `${pane.collapsed ? PANE_RAIL : pane.width}px` }}
      className={`grid min-h-[calc(100dvh-57px)] grid-cols-1 lg:min-h-0 lg:flex-1 lg:grid-rows-[minmax(0,1fr)] ${execute ? "lg:grid-cols-[minmax(0,1fr)_var(--pane)]" : "lg:grid-cols-[248px_minmax(0,1fr)_var(--pane)]"}`}
    >
      {!execute && (
        <div className="hidden border-r border-line lg:block lg:min-h-0 lg:overflow-y-auto">
          <ThreadList groups={groups} current={campaign} newHref="/create" />
        </div>
      )}
      <section aria-labelledby="desk-title" className="flex min-w-0 flex-col border-line lg:min-h-0 lg:border-r">
        <header className="flex flex-col gap-2 border-b border-line px-4 py-3 md:px-6">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <h1 id="desk-title" className="m-0 min-w-0 flex-1 truncate text-base font-semibold">
              {data.campaign.title}
            </h1>
            <StepTrack current={step} angle={angleTotal} approved={angle.approved} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-ink-2">{sopLabel(t, data.campaign.sop)}</span>
            <Chip tone={CREW_TONE[crew] ?? "neutral"} dot>
              {t("crew.label", { status: crewStatusLabel(t, crew) })}
            </Chip>
            <span className="sr-only" aria-live="polite">
              {live ? t("desk.live") : t("desk.offline")}
            </span>
            <span className="flex-1" />
            <AgentEventsSwitch checked={events} onChange={toggleEvents} />
            {canEdit && crewButton}
            {execute ? (
              <Link href={`/create/${campaign}`} className={buttonClass("ghost", "sm")}>
                {t("desk.backToThread")}
              </Link>
            ) : (
              open && (
                <Link href={`/create/${campaign}/execute`} className={buttonClass("ghost", "sm")}>
                  {t("desk.execute")}
                </Link>
              )
            )}
            <Link href={`/create/${campaign}/approve`} className={buttonClass(execute ? "primary" : "ghost", "sm")}>
              {t("desk.signoff")}
            </Link>
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 md:px-6">
          <ThreadLog
            view={view}
            events={events}
            chosen={chosen}
            canEdit={canEdit}
            open={open}
            onPick={(key) => void act(() => saveAngle({ chosen: key }))}
            onUseTask={(key) => void versionFromTask(key)}
          >
            {scoring && (
              <ScoreEditor
                initial={(anglePayload.scores as Record<string, number>) ?? {}}
                initialNotes={(anglePayload.scoreNotes as Record<string, string>) ?? {}}
                chosen={chosen}
                disabled={!canEdit}
                onClose={() => setScoring(false)}
                onSave={async (scores, notes) => {
                  await act(async () => {
                    await saveAngle({ scores, scoreNotes: notes });
                    setScoring(false);
                  });
                }}
              />
            )}
            {drafts.map((d) => (
              <SendCard
                key={d.id}
                d={d}
                by={desk.sends.find((s) => s.ref === d.ref)?.by ?? null}
                canUse={canEdit && open}
                onTarget={(target) => patch(d.id, { target })}
                onSend={() => void send(d)}
                onDrop={() => patch(d.id, { state: "dropped" })}
                onDropDetails={() => {
                  patch(d.id, { state: "dropped" });
                  if (d.inspection) void draft(dropMasked(d.inspection.text), d.agent);
                }}
                onUse={() => void versionFromDraft(d)}
              />
            ))}
            {waiting.length > 0 && (
              <section aria-label={t("waiting.title")} className="flex flex-col gap-3">
                {waiting.map((w) =>
                  w.kind === "gate" ? (
                    <GateCard
                      key="gate"
                      w={w}
                      canEdit={canEdit}
                      onRescore={() => setScoring(true)}
                      onResume={() => w.interruptId && void answer(w.interruptId, { status: "resolved" })}
                      onCancel={() => w.interruptId && void answer(w.interruptId, { status: "cancelled" })}
                    />
                  ) : w.kind === "angle_approval" ? (
                    <AngleApprovalCard key="angle_approval" w={w} busy={busy} onApprove={() => void approveAngle()} />
                  ) : w.kind === "dlp_block" ? (
                    <DlpBlockCard
                      key={w.interruptId}
                      w={w}
                      titles={titles}
                      canEdit={canEdit}
                      onRetry={() => void answer(w.interruptId, { status: "resolved" })}
                      onCancel={() => void answer(w.interruptId, { status: "cancelled" })}
                    />
                  ) : w.kind === "confirm_spend" ? (
                    <ConfirmSpendCard
                      key={w.interruptId}
                      w={w}
                      titles={titles}
                      canEdit={canEdit}
                      onGo={() => void answer(w.interruptId, { status: "resolved" })}
                      onCancel={() => void answer(w.interruptId, { status: "cancelled" })}
                    />
                  ) : w.kind === "approval" ? (
                    <ApprovalCard
                      key={w.interruptId}
                      w={w}
                      titles={titles}
                      canEdit={canEdit}
                      approveHref={`/create/${campaign}/approve`}
                      onSendBack={(redo, note) => answer(w.interruptId, { status: "resolved", payload: { approved: false, redo, note } })}
                    />
                  ) : (
                    <SignoffCard key="signoff" w={w} href={`/create/${campaign}/approve`} />
                  ),
                )}
              </section>
            )}
          </ThreadLog>
        </div>
        <div className="sticky bottom-0 border-t border-line bg-bg px-4 py-3 md:px-6">
          {notice && (
            <p role="alert" className="m-0 mb-2 text-[13px] text-bad">
              {notice}
            </p>
          )}
          <AgentComposer
            onSend={onSend}
            disabled={!canEdit}
            quick={execute ? ["@Visual", "@Copywriter", "/check-dlp"] : ["@Lead", "@BrandGuardian", "/score", "/brief"]}
            placeholder={canEdit ? undefined : t("desk.readOnly")}
            note={t("composer.compliance")}
            askFirst={data?.campaign.hubProject ? { on: view.state?.crew?.askFirst === true, onChange: (on) => void setAskFirst(on) } : undefined}
          />
        </div>
      </section>
      <div className="relative flex min-w-0 flex-col lg:min-h-0">
        {pane.collapsed ? (
          <PaneRail label={t("artifact.expand")} current={current.kind === "step" ? stepLabel(t, current.step) : formatLabel(t, current.format)} onExpand={() => pane.update({ collapsed: false })} />
        ) : (
          <PaneHandle width={pane.width} onWidth={(w) => pane.update({ width: w })} onNudge={pane.nudge} onReset={pane.reset} label={t("artifact.resize")} />
        )}
        <div className={`min-w-0 px-4 py-5 md:px-6 lg:min-h-0 lg:flex-1 lg:overflow-y-auto ${pane.collapsed ? "lg:hidden" : ""}`}>
        <ArtifactPane
          campaign={campaign}
          title={data.campaign.title}
          formats={formats.length ? formats : FORMATS.map((f) => f.key)}
          steps={data.steps}
          versions={data.versions}
          pins={data.pins}
          people={data.people}
          state={view.state}
          angleTotal={angleTotal}
          angleApproved={angle.approved}
          history={history}
          canEdit={canEdit}
          tab={current}
          onTab={setTab}
          onChange={() => void reload()}
          onCollapse={() => pane.update({ collapsed: true })}
        />
        </div>
      </div>
    </div>
  );
}
