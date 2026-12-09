"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { CONNECTORS } from "@/lib/ai/catalog";
import { angleStateOf } from "@/lib/create/angle";
import { CREATE_STEPS, FORMATS, type FormatKey, type StepKey } from "@/lib/create/flow";
import { planChannels } from "@/lib/create/direction";
import { imcPlanOf } from "@/lib/create/imc";
import { BP, SAFE_MARGIN, headOf, outsideSafeArea, pinAt, timecode, undoTarget } from "@/lib/create/proofing";
import { agentById } from "@/lib/design/agents";
import type { Translate } from "@/lib/i18n";
import { provenanceOf, type Provenance, type ThreadState } from "@/lib/thread/timeline";
import { api } from "../create/api";
import type { PinRow, StepRow, VersionRow } from "../create/types";
import { PaperLabel } from "../ui/ArtifactFrame";
import { Button } from "../ui/Button";
import { Markdown } from "../ui/Markdown";
import { useT } from "../ui/PrefsProvider";
import { DirectionDocs } from "./DirectionDocs";
import { ImcPlanDoc } from "./ImcPlanDoc";
import { formatLabel, stepLabel } from "./labels";
import { PanelIcon, paneButton } from "./PaneSplit";

// The live artifact at the right of the thread: the steps' documents (the brief, research, empathy and the angle)
// and each format of the SOP once the angle passes, with its versions, its pins (by coordinates on a frame, by
// seconds on a storyboard) and where the live version came from.

export type ArtifactTab = { kind: "step"; step: StepKey } | { kind: "format"; format: FormatKey };

const DOC_STEPS: StepKey[] = ["context", "research", "empathy", "angle", "translate"];

/** The provenance line of a version: the agent, the connector or hub run, the masking and who approved the send. */
export function provenanceLine(t: Translate, p: Provenance): string {
  const parts = [`v${p.version}`, agentById(p.agent).name];
  if (p.target === null) parts.push(p.author ? t("prov.written", { name: p.author }) : t("prov.writtenAnon"));
  else parts.push(p.target === "hub" ? t("prov.hub") : (CONNECTORS.find((c) => c.id === p.target)?.label ?? p.target));
  if (p.mode === "checked") parts.push(t("prov.checked"));
  else if (p.maskedBy) parts.push(t("prov.masked", { mode: p.mode ?? "" }));
  else if (p.mode === "off") parts.push(t("prov.policyOff"));
  if (p.approvedBy) parts.push(t("prov.approved", { name: p.approvedBy }));
  if (p.run !== null) parts.push(t("prov.run", { run: p.run }));
  return parts.join(", ");
}

interface Props {
  campaign: string;
  /** The campaign's title: the name of an exported plan. */
  title?: string;
  formats: readonly FormatKey[];
  steps: StepRow[];
  versions: VersionRow[];
  pins: PinRow[];
  people: Record<string, string>;
  state: ThreadState | null;
  angleTotal: number | null;
  /** A person allowed to sign approved the angle's current version: the formats open. */
  angleApproved: boolean;
  /** The angle totals saved so far, oldest first. */
  history: number[];
  canEdit: boolean;
  tab: ArtifactTab;
  onTab: (tab: ArtifactTab) => void;
  onChange: () => void;
  /** Fold the pane to a rail (wide screens). */
  onCollapse?: () => void;
}

function TabButton({ on, locked, onClick, children, id }: { on: boolean; locked?: boolean; onClick: () => void; children: string; id: string }) {
  return (
    <button
      type="button"
      role="tab"
      id={id}
      aria-selected={on}
      tabIndex={on ? 0 : -1}
      onClick={onClick}
      className={`inline-flex h-11 shrink-0 cursor-pointer items-center gap-1.5 rounded-lg px-3 text-[13px] font-semibold transition-colors duration-150 sm:h-8 ${
        on ? "bg-panel-2 text-ink" : "text-ink-2 hover:bg-hover hover:text-ink"
      }`}
    >
      {on && <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-signal" />}
      {children}
      {locked && (
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <rect x="5" y="11" width="14" height="10" rx="2" />
          <path d="M8 11V7a4 4 0 0 1 8 0v4" />
        </svg>
      )}
    </button>
  );
}

export function ArtifactPane(p: Props) {
  const t = useT();
  const id = useId();
  const open = p.angleApproved;
  const tabs: ArtifactTab[] = [...DOC_STEPS.map((step) => ({ kind: "step" as const, step })), ...p.formats.map((format) => ({ kind: "format" as const, format }))];
  const same = (a: ArtifactTab, b: ArtifactTab) => (a.kind === "step" && b.kind === "step" ? a.step === b.step : a.kind === "format" && b.kind === "format" && a.format === b.format);
  const current = tabs.findIndex((x) => same(x, p.tab));

  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const next = tabs[(current + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length]!;
    p.onTab(next);
    requestAnimationFrame(() => document.getElementById(`${id}-tab-${tabs.indexOf(next)}`)?.focus());
  }

  return (
    <aside aria-label={t("artifact.label")} className="flex min-w-0 flex-col gap-3">
      <div className="flex items-start gap-1">
      <div role="tablist" aria-label={t("artifact.tabs")} onKeyDown={onKey} className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto pb-1">
        {tabs.map((x, i) => (
          <TabButton
            key={x.kind === "step" ? x.step : x.format}
            id={`${id}-tab-${i}`}
            on={i === current}
            locked={x.kind === "format" && !open}
            onClick={() => p.onTab(x)}
          >
            {x.kind === "step" ? stepLabel(t, x.step) : formatLabel(t, x.format)}
          </TabButton>
        ))}
      </div>
      {p.onCollapse && (
        <button type="button" onClick={p.onCollapse} aria-label={t("artifact.collapse")} title={t("artifact.collapse")} aria-expanded className={`${paneButton} hidden lg:inline-flex`}>
          <PanelIcon open={false} />
        </button>
      )}
      </div>
      <div role="tabpanel" aria-labelledby={`${id}-tab-${current}`}>
        {p.tab.kind === "step" ? (
          <StepDoc key={p.tab.step} {...p} step={p.tab.step} />
        ) : open ? (
          <FormatBoard key={p.tab.format} {...p} format={p.tab.format} />
        ) : (
          <p className="m-0 rounded-xl border border-warn bg-warn-soft p-3.5 text-[13px] text-ink">{t("artifact.locked", { total: p.angleTotal ?? 0 })}</p>
        )}
      </div>
    </aside>
  );
}

type Opt = { key: string; text: string; est?: number };

/** A step's document: its notes on the paper sheet, and for the angle its options. */
function StepDoc({ campaign, title, steps, versions, pins, formats, angleApproved, canEdit, step, history, onChange }: Props & { step: StepKey }) {
  const t = useT();
  const id = useId();
  const row = steps.find((s) => s.step === step);
  const payload = row?.payload ?? {};
  const notes = typeof payload.notes === "string" ? payload.notes : "";
  const options = (Array.isArray(payload.options) ? payload.options : []) as Opt[];
  const chosen = typeof payload.chosen === "string" ? options.find((o) => o.key === payload.chosen) : undefined;
  const imc = step === "research" ? imcPlanOf(payload) : null;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(notes);
  const [opts, setOpts] = useState<Opt[]>(options);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!editing) {
      setDraft(notes);
      setOpts(options);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notes, JSON.stringify(options), editing]);

  async function save() {
    setError("");
    try {
      // The crew's IMC plan is not the team's to send back: the route keeps it.
      const next: Record<string, unknown> = { ...Object.fromEntries(Object.entries(payload).filter(([k]) => k !== "imcPlan")), notes: draft };
      if (step === "angle") next.options = opts.filter((o) => o.text.trim()).map((o, i) => ({ ...o, key: String.fromCharCode(65 + i), text: o.text.trim() }));
      await api(`/api/campaigns/${campaign}/steps/${step}`, { method: "PUT", body: { payload: next } });
      setEditing(false);
      onChange();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const hint = CREATE_STEPS.find((s) => s.key === step);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 text-[15px] font-semibold">{step === "angle" && chosen ? t("artifact.angleOf", { key: chosen.key }) : stepLabel(t, step)}</h2>
        {step === "angle" && history.length > 0 && <span className="rounded-md border border-line-2 px-[7px] py-[3px] font-mono text-[11px] text-ink-2">{t("artifact.scored", { n: history.length })}</span>}
        <span className="flex-1" />
        {canEdit && !editing && (
          <Button size="sm" onClick={() => setEditing(true)}>
            {t("action.edit")}
          </Button>
        )}
      </div>
      {editing ? (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <label htmlFor={`${id}-notes`} className="text-[13px] font-semibold">
            {t("artifact.notes")}
          </label>
          <p className="m-0 text-xs text-ink-3">{hint?.hint}</p>
          <textarea id={`${id}-notes`} rows={8} value={draft} onChange={(e) => setDraft(e.target.value)} className="rounded-lg border border-line bg-field p-3 text-sm" />
          {step === "angle" && (
            <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
              <legend className="mb-1 text-[13px] font-semibold">{t("angle.options")}</legend>
              {opts.map((o, i) => (
                <div key={i} className="flex gap-2">
                  <span className="mt-3 w-4 font-mono text-xs text-ink-3">{String.fromCharCode(65 + i)}</span>
                  <label className="flex-1">
                    <span className="sr-only">{t("angle.option", { key: String.fromCharCode(65 + i) })}</span>
                    <input
                      value={o.text}
                      maxLength={280}
                      onChange={(e) => setOpts(opts.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))}
                      className="h-11 w-full rounded-lg border border-line bg-field px-3 text-sm"
                    />
                  </label>
                  <Button variant="quiet" size="icon" aria-label={t("angle.remove", { key: String.fromCharCode(65 + i) })} onClick={() => setOpts(opts.filter((_, j) => j !== i))} className="h-11 w-11">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                      <path d="M18 6 6 18M6 6l12 12" />
                    </svg>
                  </Button>
                </div>
              ))}
              {opts.length < 5 && (
                <Button size="sm" onClick={() => setOpts([...opts, { key: "", text: "" }])}>
                  {t("angle.add")}
                </Button>
              )}
            </fieldset>
          )}
          <div className="flex gap-2">
            <Button type="submit" variant="primary">
              {t("action.save")}
            </Button>
            <Button onClick={() => setEditing(false)}>{t("action.cancel")}</Button>
          </div>
        </form>
      ) : (
        <article className="flex flex-col gap-4 rounded-xl border border-paper-line bg-paper px-6 py-7 text-paper-ink shadow-[0_10px_30px_rgba(0,0,0,.18)]">
          <PaperLabel>{stepLabel(t, step)}</PaperLabel>
          {step === "angle" && chosen && <h3 className="m-0 font-serif text-2xl font-medium leading-snug">{chosen.text}</h3>}
          {notes ? (
            step === "research" ? (
              <Markdown text={notes} paper />
            ) : (
              <p className="m-0 whitespace-pre-wrap text-sm leading-relaxed">{notes}</p>
            )
          ) : (
            <p className="m-0 text-sm text-paper-ink-2">{t("artifact.empty")}</p>
          )}
          {step === "angle" && options.length > 0 && (
            <>
              <PaperLabel>{t("angle.options")}</PaperLabel>
              <ul className="m-0 flex flex-col gap-1 pl-5 text-sm">
                {options.map((o) => (
                  <li key={o.key}>
                    <strong className="font-mono text-xs">{o.key}</strong> {o.text}
                  </li>
                ))}
              </ul>
            </>
          )}
        </article>
      )}
      {imc && !editing && <ImcPlanDoc plan={imc} title={title ?? ""} />}
      {step === "translate" && !editing && (
        <DirectionDocs
          campaign={campaign}
          formats={formats}
          versions={versions}
          pins={pins}
          channels={planChannels(imcPlanOf(steps.find((s) => s.step === "research")?.payload))}
          canEdit={canEdit}
          open={angleApproved}
          onChange={onChange}
        />
      )}
      {step === "angle" && <AngleApprovalLine payload={payload} score={row?.score ?? null} />}
      {step === "angle" && history.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-ink-3">
          <span>{t("artifact.history")}</span>
          {history.map((h, i) => (
            <span key={i} className={h >= 28 ? "text-signal-ink" : ""}>
              {t("artifact.scoreN", { n: i + 1, total: h })}
            </span>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="m-0 text-[13px] text-bad">
          {error}
        </p>
      )}
    </div>
  );
}

/** Who approved the angle, when, which version and at what total; or that the angle changed since. */
function AngleApprovalLine({ payload, score }: { payload: Record<string, unknown>; score: number | null }) {
  const t = useT();
  const state = angleStateOf({ payload, score });
  const a = state.approval;
  if (!a) return null;
  return (
    <p className={`m-0 text-[12.5px] ${state.approved ? "text-signal-ink" : "text-warn"}`}>
      {state.approved ? t("angle.approval.done", { name: a.name, at: new Date(a.at).toLocaleString(), version: a.version, total: a.total }) : t("angle.approval.stale", { version: a.version })}
    </p>
  );
}

/** One format: its live version on the board, the safe grid, pins, the versions and where the live one came from. */
function FormatBoard({ campaign, versions, pins, people, state, canEdit, format, onChange }: Props & { format: FormatKey }) {
  const t = useT();
  const id = useId();
  const spec = FORMATS.find((f) => f.key === format)!;
  const mine = versions.filter((v) => v.format === format);
  const head = headOf(mine);
  const [grid, setGrid] = useState(true);
  const [draft, setDraft] = useState("");
  const [pinDraft, setPinDraft] = useState<{ x: number; y: number } | null>(null);
  const [pinBody, setPinBody] = useState("");
  const [seconds, setSeconds] = useState("0");
  const [error, setError] = useState("");
  const board = useRef<HTMLDivElement>(null);
  const headPins = pins.filter((x) => x.versionId === head?.id);
  const timed = format === "storyboard";

  async function act(fn: () => Promise<unknown>) {
    setError("");
    try {
      await fn();
      onChange();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const addVersion = () =>
    act(async () => {
      await api(`/api/campaigns/${campaign}/versions`, { method: "POST", body: { format, body: draft } });
      setDraft("");
    });
  const undo = () => act(() => api(`/api/campaigns/${campaign}/versions/undo`, { method: "POST", body: { format } }));
  const addPin = () =>
    act(async () => {
      if (!head) return;
      const pin = timed ? { kind: "timecode", timeMs: Math.round(Number(seconds) * 1000), body: pinBody } : { kind: "frame", ...pinDraft, body: pinBody };
      await api(`/api/versions/${head.id}/pins`, { method: "POST", body: pin });
      setPinBody("");
      setPinDraft(null);
    });

  const prov = head ? provenanceOf(head, state, people) : null;
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 text-[15px] font-semibold">{formatLabel(t, format)}</h2>
        <span className="rounded-md border border-line-2 px-[7px] py-[3px] font-mono text-[11px] text-ink-2">{head ? t("artifact.live", { n: head.version }) : t("artifact.noVersion")}</span>
        <span className="flex-1" />
        {spec.ratio && (
          <label className="inline-flex min-h-11 items-center gap-2 text-xs text-ink-2 sm:min-h-8">
            <input type="checkbox" className="h-4 w-4" checked={grid} onChange={(e) => setGrid(e.target.checked)} />
            {t("artifact.grid", { n: SAFE_MARGIN * 100 })}
          </label>
        )}
        {canEdit && (
          <Button size="sm" disabled={!undoTarget(mine)} onClick={undo}>
            {t("artifact.undo")}
          </Button>
        )}
      </div>

      {spec.ratio ? (
        <figure className="m-0">
          <div
            ref={board}
            role={head && !timed && canEdit ? "button" : "img"}
            tabIndex={head && !timed && canEdit ? 0 : undefined}
            aria-label={head ? t("artifact.boardOf", { format: formatLabel(t, format), n: head.version }) : formatLabel(t, format)}
            onClick={(e) => {
              if (!head || timed || !canEdit) return;
              setPinDraft(pinAt(board.current!.getBoundingClientRect(), e.clientX, e.clientY));
            }}
            onKeyDown={(e) => {
              if (head && !timed && canEdit && (e.key === "Enter" || e.key === " ")) {
                e.preventDefault();
                setPinDraft({ x: BP / 2, y: BP / 2 });
              }
            }}
            style={{ aspectRatio: `${spec.ratio[0]} / ${spec.ratio[1]}` }}
            className={`relative mx-auto max-h-[56vh] max-w-full overflow-hidden rounded-xl border border-paper-line bg-paper text-paper-ink ${head && !timed && canEdit ? "cursor-crosshair" : ""}`}
          >
            <p className="absolute inset-0 m-0 grid place-items-center overflow-hidden whitespace-pre-wrap p-[16%] text-center text-sm">{head?.body ?? t("artifact.addFirst")}</p>
            {grid && <div aria-hidden className="pointer-events-none absolute border border-dashed border-paper-ink-2/60" style={{ inset: `${SAFE_MARGIN * 100}%` }} />}
            {headPins
              .filter((x) => x.kind === "frame")
              .map((x, i) => (
                <span
                  key={x.id}
                  aria-hidden
                  className={`absolute flex h-6 w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full font-mono text-[11px] font-semibold ${
                    outsideSafeArea({ x: x.x!, y: x.y! }) ? "bg-bad-fill text-on-bad" : "bg-signal text-on-signal"
                  }`}
                  style={{ left: `${(x.x! / BP) * 100}%`, top: `${(x.y! / BP) * 100}%` }}
                >
                  {i + 1}
                </span>
              ))}
            {pinDraft && (
              <span aria-hidden className="absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-warn" style={{ left: `${(pinDraft.x / BP) * 100}%`, top: `${(pinDraft.y / BP) * 100}%` }} />
            )}
          </div>
          {head && canEdit && !timed && !pinDraft && <figcaption className="mt-1.5 text-xs text-ink-3">{t("artifact.pinHint")}</figcaption>}
        </figure>
      ) : (
        <article className="whitespace-pre-wrap rounded-xl border border-paper-line bg-paper px-6 py-7 text-sm leading-relaxed text-paper-ink">
          {head?.body ?? t("artifact.addFirst")}
        </article>
      )}

      {head && canEdit && spec.ratio !== null && (timed || pinDraft) && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void addPin();
          }}
        >
          {timed && (
            <label className="flex flex-col gap-1 text-xs text-ink-2">
              {t("artifact.at")}
              <input type="number" min={0} step={0.1} value={seconds} onChange={(e) => setSeconds(e.target.value)} className="h-11 w-24 rounded-lg border border-line bg-field px-2 text-sm text-ink sm:h-9" />
            </label>
          )}
          {pinDraft && !timed && <span className="font-mono text-xs text-ink-3">{t("artifact.pinAt", { x: Math.round(pinDraft.x / 100), y: Math.round(pinDraft.y / 100) })}</span>}
          <label className="flex min-w-[180px] flex-1 flex-col gap-1 text-xs text-ink-2">
            {t("artifact.pinComment")}
            <input value={pinBody} maxLength={2000} onChange={(e) => setPinBody(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-2.5 text-sm text-ink sm:h-9" />
          </label>
          <Button type="submit" variant="primary" disabled={!pinBody.trim()} className="h-11 sm:h-9">
            {t("artifact.pin")}
          </Button>
          {pinDraft && (
            <Button onClick={() => setPinDraft(null)} className="h-11 sm:h-9">
              {t("action.cancel")}
            </Button>
          )}
        </form>
      )}

      {headPins.length > 0 && (
        <section aria-labelledby={`${id}-pins`}>
          <h3 id={`${id}-pins`} className="m-0 mb-2 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3">
            {t("artifact.pins")}
          </h3>
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {headPins.map((x, i) => (
              <li key={x.id} className="flex gap-2.5 text-[13px]">
                <span aria-hidden className="flex h-5 w-5 flex-none items-center justify-center rounded-full bg-panel-2 font-mono text-[11px]">
                  {x.kind === "frame" ? i + 1 : ""}
                </span>
                <div>
                  <span className="sr-only">{x.kind === "frame" ? t("artifact.pinN", { n: i + 1 }) : ""}</span>
                  {x.kind === "timecode" && <span className="mr-1.5 font-mono text-xs text-ink-2">{timecode(x.timeMs ?? 0)}</span>}
                  <strong className="font-semibold">{x.author}:</strong> {x.body}
                  {x.kind === "frame" && outsideSafeArea({ x: x.x!, y: x.y! }) && <div className="text-xs text-bad">{t("artifact.outsideSafe")}</div>}
                  <div className="text-xs text-ink-3">{x.resolved ? t("artifact.pinResolved") : t("artifact.pinOpen")}</div>
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}

      {mine.length > 0 && (
        <section aria-labelledby={`${id}-versions`}>
          <h3 id={`${id}-versions`} className="m-0 mb-2 font-mono text-[11px] font-medium uppercase tracking-[.08em] text-ink-3">
            {t("artifact.versions")}
          </h3>
          <ol className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {[...mine].reverse().map((v) => (
              <li key={v.id} className={`rounded-md border px-2 py-1 font-mono text-[11px] ${v.id === head?.id ? "border-signal text-signal-ink" : "border-line text-ink-3"} ${v.reverted ? "line-through" : ""}`}>
                {v.reverted ? t("artifact.versionUndone", { n: v.version }) : `v${v.version}`}
              </li>
            ))}
          </ol>
        </section>
      )}

      {prov && <p className="m-0 font-mono text-[11px] leading-relaxed text-ink-3">{provenanceLine(t, prov)}</p>}

      {canEdit && (
        <form
          className="flex flex-col gap-2 border-t border-line pt-3"
          onSubmit={(e) => {
            e.preventDefault();
            void addVersion();
          }}
        >
          <label htmlFor={`${id}-new`} className="text-[13px] font-semibold">
            {t("artifact.newVersion")}
          </label>
          <textarea id={`${id}-new`} rows={3} value={draft} maxLength={64000} onChange={(e) => setDraft(e.target.value)} className="rounded-lg border border-line bg-field p-2.5 text-sm" />
          <div>
            <Button type="submit" disabled={!draft.trim()}>
              {t("artifact.saveVersion")}
            </Button>
          </div>
        </form>
      )}
      {error && (
        <p role="alert" className="m-0 text-[13px] text-bad">
          {error}
        </p>
      )}
    </div>
  );
}

