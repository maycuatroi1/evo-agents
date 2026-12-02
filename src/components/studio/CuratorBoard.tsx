"use client";

import { useCallback, useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import { api } from "@/components/create/api";
import { AgentName } from "@/components/ui/AgentMark";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { CrewRole } from "@/lib/crew/roles";
import type { KeptRow } from "@/lib/curator/history";
import { agentsOf, nextStrategy, type Applied, type CycleAction, type DiffBlock, type Pattern, type Proposal, type Quote, type ReadStats, type Replay } from "@/lib/curator/loop";
import { agentById, type AgentId } from "@/lib/design/agents";
import type { MessageKey } from "@/lib/i18n";
import { answeredText } from "@/lib/model/answered";
import type { SpaceOption } from "./SpacePage";
import { streamWhileVisible } from "@/components/ui/visibleStream";
import { SpaceSelect, useSpace } from "./SpaceSelect";

interface Cycle {
  id: string;
  step: string;
  status: "open" | "approved" | "rejected" | "reverted";
  signals: { id: string; source: string; text: string }[];
  patterns: Pattern[];
  proposal: Proposal | null;
  testSet: unknown[];
  replay: Replay | null;
  read: ReadStats | null;
  applied: Applied | null;
  createdAt: string;
  decidedAt: string | null;
  revertedAt: string | null;
}

interface Board {
  cycles: Cycle[];
  role: string;
  hubProject: string | null;
  number: number;
  nextAt: string;
  diff: DiffBlock[];
  kept: KeptRow[];
}

interface Answer {
  q: string;
  mode: "hub" | "local";
  total: number | null;
  quotes: Quote[];
}

const MANAGER = new Set(["creative_director", "cmo"]);
const DAY = 86_400_000;

/** The design system's agent of each crew role. */
const AGENT_OF: Record<CrewRole, AgentId> = {
  lead: "lead",
  brand_guardian: "brand",
  compliance: "compliance",
  copywriter: "copy",
  visual: "visual",
  producer: "producer",
};

const SOURCE_TAG: Record<Quote["source"], MessageKey> = {
  pin: "curator.tag.pin",
  return: "curator.tag.return",
  thread: "curator.tag.thread",
  run: "curator.tag.run",
  hub: "curator.tag.hub",
};

const WITHHELD: Record<NonNullable<Quote["withheld"]>, MessageKey> = {
  blocked: "curator.withheld.blocked",
  unavailable: "curator.withheld.unavailable",
  no_project: "curator.withheld.noProject",
};

const STATUS: Record<Cycle["status"], { key: MessageKey; fg: string }> = {
  open: { key: "curator.status.open", fg: "text-warn" },
  approved: { key: "curator.status.approved", fg: "text-ok" },
  rejected: { key: "curator.status.rejected", fg: "text-ink-3" },
  reverted: { key: "curator.status.reverted", fg: "text-ink-3" },
};

const ROW: Record<DiffBlock["lines"][number]["op"], string> = {
  "+": "bg-ok-soft text-ok",
  "-": "bg-bad-soft text-bad",
  " ": "text-ink-2",
};

const day = (iso: string | number | null | undefined) => (iso === null || iso === undefined ? "" : new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }));
const pct = (r: number | null) => (r === null ? "-" : `${Math.round(r * 100)}%`);

/** The loop mark of the Curator, in ink: it is a crew agent with no colour of its own. */
function CuratorMark({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden className="text-a-cur">
      <path d="M21 12a9 9 0 1 1-2.6-6.4L21 8" />
      <path d="M21 3v5h-5" />
    </svg>
  );
}

function Spark({ trend, label }: { trend: (number | null)[]; label: string }) {
  const pts = trend.map((v, i) => (v === null ? null : `${2 + i * 12},${16 - v * 14}`)).filter(Boolean);
  return (
    <svg width={2 + (trend.length - 1) * 12 + 2} height="18" viewBox={`0 0 ${2 + (trend.length - 1) * 12 + 2} 18`} role="img" aria-label={label}>
      {pts.length > 1 ? <polyline points={pts.join(" ")} fill="none" stroke="currentColor" strokeWidth="1.6" /> : <line x1="2" y1="16" x2={2 + (trend.length - 1) * 12} y2="16" stroke="var(--line-2)" strokeWidth="1" />}
    </svg>
  );
}

const NEED_ADMIN: Partial<Record<MessageKey, MessageKey>> = {
  "curator.done.approved": "curator.done.approvedNeedAdmin",
  "curator.done.reverted": "curator.done.revertedNeedAdmin",
};

const label = "font-mono text-[11px] tracking-[0.06em] text-ink-3";
const panel = "rounded-[var(--radius-card)] border border-line bg-panel";

export function CuratorBoard({ spaces }: { spaces: SpaceOption[] }) {
  const t = useT();
  const { slug, setSlug } = useSpace(spaces);
  const [board, setBoard] = useState<Board | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState(0);
  const [ask, setAsk] = useState("");
  const [answers, setAnswers] = useState<Answer[]>([]);

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      setBoard(await api<Board>(`/api/spaces/${slug}/curator`));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug]);
  useEffect(() => {
    setAnswers([]);
    setSel(0);
    void load();
  }, [load]);
  // A hub replay that ends, or a Curator proposal of this space's project, refreshes the board.
  useEffect(() => {
    if (!slug) return;
    const refresh = () => void load();
    // A hidden tab lets go of its stream; shown again, it reloads what it may have missed.
    return streamWhileVisible(
      () => {
        const source = new EventSource(`/api/spaces/${slug}/events`);
        source.addEventListener("task.result", refresh);
        source.addEventListener("curator.proposal", refresh);
        return source;
      },
      { onReopen: refresh },
    );
  }, [slug, load]);

  async function act(run: () => Promise<unknown>, done: MessageKey) {
    setMessage("");
    setBusy(true);
    try {
      const out = (await run()) as { needAdmin?: string[] } | undefined;
      // Agents the hub keeps for its project admins were left as they are: the message names them.
      const needAdmin = out?.needAdmin ?? [];
      const partial = needAdmin.length ? NEED_ADMIN[done] : undefined;
      setMessage(partial ? t(partial, { agents: needAdmin.map((h) => `@${h}`).join(", ") }) : t(done));
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const step = (c: Cycle, action: CycleAction, done: MessageKey) => act(() => api(`/api/curator/${c.id}`, { method: "POST", body: { action } }), done);

  async function onAsk(e: FormEvent) {
    e.preventDefault();
    const q = ask.trim();
    if (q.length < 2) return;
    setMessage("");
    try {
      const out = await api<Answer>(`/api/spaces/${slug}/curator/ask`, { method: "POST", body: { q } });
      setAnswers((a) => [...a, out]);
      setAsk("");
    } catch (err) {
      setMessage((err as Error).message);
    }
  }

  const cycles = board?.cycles ?? [];
  const open = cycles.find((c) => c.status === "open");
  const cycle = open ?? cycles[0];
  const role = board?.role ?? "";
  const manager = MANAGER.has(role);
  const patterns = cycle?.patterns ?? [];
  const cur = patterns[Math.min(sel, patterns.length - 1)];
  const verdict = cycle?.replay?.verdict ?? null;
  const waiting = open?.step === "replay" && verdict ? 1 : 0;
  const nextIn = board ? Math.ceil((Date.parse(board.nextAt) - Date.now()) / DAY) : 0;
  const read = cycle?.read;
  const curQuotes = cur?.quotes ?? [];

  function onListKey(e: KeyboardEvent<HTMLDivElement>) {
    if (!patterns.length) return;
    const n = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
    if (!n) return;
    e.preventDefault();
    const next = (sel + n + patterns.length) % patterns.length;
    setSel(next);
    (e.currentTarget.querySelectorAll<HTMLButtonElement>("[role=option]")[next])?.focus();
  }

  const diff: DiffBlock[] =
    open || !cycle?.applied
      ? (board?.diff ?? [])
      : [
          ...(cycle.applied.banned.length ? [{ target: "brain" as const, title: t("curator.diff.banned"), lines: cycle.applied.banned.map((b) => ({ op: "+" as const, text: `"${b}"` })) }] : []),
          ...(cycle.applied.block ? [{ target: "brain" as const, title: t("curator.diff.layer5"), lines: cycle.applied.block.split("\n").map((l) => ({ op: "+" as const, text: l })) }] : []),
          ...cycle.applied.templates.map((p) => ({ target: "pop" as const, title: `pop / ${p.slug} / v${p.fromVersion} to v${p.version}`, lines: [] })),
          ...cycle.applied.agents.map((a) => ({ target: "agent" as const, title: `agents / ${a.handle} / instructions`, lines: a.after.slice(a.before.length).trim().split("\n").map((l) => ({ op: "+" as const, text: l })) })),
        ];

  return (
    <div className="mt-4 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <SpaceSelect spaces={spaces} value={slug} onChange={setSlug} />
        {!open && role && (
          <Button variant="primary" size="sm" disabled={busy} onClick={() => act(() => api(`/api/spaces/${slug}/curator`, { method: "POST", body: {} }), "curator.done.captured")}>
            {t("curator.start")}
          </Button>
        )}
        <Button variant="quiet" size="sm" onClick={() => void load()}>
          {t("curator.refresh")}
        </Button>
      </div>
      <p aria-live="polite" className="m-0 min-h-5 text-sm text-ink-2">
        {message}
      </p>

      <div className={`${panel} flex min-h-[640px] flex-col overflow-hidden`}>
        <header className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2.5 border-b border-line px-[18px] py-2.5">
          <div className="min-w-0 flex-[1_1_320px]">
            <h2 className="m-0 text-[15px] font-semibold">{t("curator.cycle", { n: board?.number ?? 0 })}</h2>
            <div className="mt-0.5 text-xs text-ink-3">
              {read ? t("curator.read", { threads: read.threads, messages: read.messages, from: day(read.from), to: day(read.to) }) : t("curator.readNone")}
            </div>
          </div>
          {open ? (
            <Chip tone="warn" dot>
              {waiting ? t("curator.waiting") : t("curator.inProgress")}
            </Chip>
          ) : (
            <Chip tone="neutral">{t("curator.allDecided")}</Chip>
          )}
          <span className="font-mono text-[11px] text-ink-3">{nextIn > 0 ? t("curator.nextIn", { n: nextIn }) : t("curator.nextDue")}</span>
        </header>

        <div className="flex flex-1 flex-wrap items-stretch">
          {/* The conversation with the Curator: its findings and what people asked it. */}
          <section aria-label={t("curator.conversation")} className="flex min-w-0 flex-[1_1_340px] flex-col border-b border-line lg:border-r lg:border-b-0">
            <div role="log" className="flex flex-1 flex-col gap-3.5 px-[18px] pt-[18px] pb-2.5">
              <div className="flex gap-2.5">
                <span aria-hidden className="flex h-7 w-7 flex-none items-center justify-center rounded-lg border border-line bg-panel-2">
                  <CuratorMark />
                </span>
                <div className="flex min-w-0 flex-1 flex-col gap-2">
                  <div>
                    <strong className="font-semibold">Curator</strong> <span className="text-xs text-ink-3">{day(cycle?.createdAt)}</span>
                  </div>
                  <p className="m-0 leading-relaxed">
                    {!cycle
                      ? t("curator.intro.none")
                      : patterns.length
                        ? t("curator.intro", { threads: read?.threads ?? 0, notes: cycle.signals.length, patterns: patterns.length })
                        : t("curator.intro.captured", { notes: cycle.signals.length })}
                  </p>
                  {cycle?.proposal?.groupedBy && (
                    <p className={`m-0 text-xs ${cycle.proposal.groupedBy.path === "model" ? "text-ink-3" : "text-warn"}`}>
                      {t("answer.label")}: {answeredText(cycle.proposal.groupedBy, t)}
                    </p>
                  )}
                  {patterns.length > 0 && (
                    <div role="listbox" aria-label={t("curator.findings")} className="flex flex-col gap-1.5" onKeyDown={onListKey}>
                      {patterns.map((p, i) => {
                        const on = cur?.key === p.key;
                        const agent = agentsOf(p)[0];
                        return (
                          <button
                            key={p.key}
                            type="button"
                            role="option"
                            aria-selected={on}
                            tabIndex={on ? 0 : -1}
                            onClick={() => setSel(i)}
                            className={`flex cursor-pointer flex-col gap-1 rounded-xl border px-3 py-2.5 text-left transition-colors duration-150 motion-reduce:transition-none ${on ? "border-signal bg-panel-2" : "border-line bg-panel hover:bg-hover"}`}
                          >
                            <span className="flex items-center gap-2">
                              <span className="font-mono text-[11px] text-ink-3">F{i + 1}</span>
                              <span className="flex-1 text-[13.5px] font-semibold">{p.kind === "topic" ? p.label : `"${p.label}"`}</span>
                            </span>
                            <span className="flex flex-wrap gap-2.5 text-xs text-ink-3">
                              <span>
                                {t("curator.seen", { n: p.count })}
                                {agent ? `, ${AGENT_NAMES[agent]}` : ""}
                              </span>
                              <span className={STATUS[cycle!.status].fg}>{t(STATUS[cycle!.status].key)}</span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>
              {answers.map((a, i) => (
                <div key={i} className="flex flex-col gap-2">
                  <div className="max-w-[88%] self-end rounded-xl bg-panel-2 px-3 py-2 text-sm">{a.q}</div>
                  <div className="flex gap-2.5">
                    <span aria-hidden className="flex h-7 w-7 flex-none items-center justify-center rounded-lg border border-line bg-panel-2">
                      <CuratorMark />
                    </span>
                    <div className="flex min-w-0 flex-1 flex-col gap-1.5 text-sm">
                      <p className="m-0 leading-relaxed">
                        {a.total === null ? t("curator.ask.unavailable") : a.mode === "hub" ? t("curator.ask.hub", { n: a.total }) : t("curator.ask.local", { n: a.total })}
                      </p>
                      {a.quotes.map((q) => (
                        <QuoteCard key={q.signalId} q={q} />
                      ))}
                    </div>
                  </div>
                </div>
              ))}
            </div>
            <form onSubmit={onAsk} className="flex gap-2 border-t border-line p-3">
              <label htmlFor="curator-ask" className="sr-only">
                {t("curator.ask")}
              </label>
              <input
                id="curator-ask"
                value={ask}
                onChange={(e) => setAsk(e.target.value)}
                placeholder={t("curator.ask.placeholder")}
                maxLength={300}
                className="h-[38px] min-w-0 flex-1 rounded-[10px] border border-field bg-panel-2 px-3 text-sm"
              />
              <Button type="submit" variant="ghost" disabled={ask.trim().length < 2}>
                {t("curator.ask")}
              </Button>
            </form>
          </section>

          {/* The selected finding, its evidence, the cycle's proposed change, its replay and the decision. */}
          <section aria-label={t("curator.proposal")} className="flex min-w-0 flex-[2_1_440px] flex-col gap-[18px] border-b border-line p-[18px] lg:border-r lg:border-b-0">
            {!cycle && <p className="m-0 text-ink-3">{t("curator.empty")}</p>}
            {cycle && !cur && <p className="m-0 text-ink-3">{cycle.step === "capture" ? t("curator.capturedHint") : t("curator.noRepeat")}</p>}
            {cur && (
              <>
                <div className="flex flex-col gap-2">
                  <div className={label}>{t("curator.findingFor", { id: `F${patterns.indexOf(cur) + 1}` })}</div>
                  <h3 className="m-0 font-serif text-2xl leading-tight font-medium">{cur.kind === "topic" ? cur.label : `"${cur.label}"`}</h3>
                  <div className="flex flex-wrap gap-1.5">
                    <Chip>{t("curator.seenThreads", { n: cur.threads ?? cur.count })}</Chip>
                    {agentsOf(cur).map((r) => (
                      <Chip key={r}>{t("curator.agentTag", { name: AGENT_NAMES[r] })}</Chip>
                    ))}
                    {typeof cur.historyHits === "number" && <Chip>{t("curator.historyHits", { n: cur.historyHits })}</Chip>}
                  </div>
                </div>
                <div className="flex flex-col gap-2">
                  <div className={label}>{t("curator.evidence")}</div>
                  {curQuotes.length === 0 && <p className="m-0 text-sm text-ink-3">{t("curator.evidence.none")}</p>}
                  <div className="grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(220px,1fr))]">
                    {curQuotes.map((q) => (
                      <QuoteCard key={q.signalId} q={q} />
                    ))}
                  </div>
                </div>
              </>
            )}
            {cycle?.proposal && diff.length > 0 && (
              <div className="flex flex-col gap-2">
                <div className={label}>
                  {t("curator.change")}
                  {open && cycle.proposal.strategy ? `, ${t(`curator.strategy.${cycle.proposal.strategy}`)}` : ""}
                </div>
                <div className="overflow-x-auto rounded-xl border border-line font-mono text-[12.5px] leading-relaxed">
                  {diff.map((b, i) => (
                    <div key={i}>
                      <div className="bg-panel-2 px-3 py-1 text-ink-3">{b.title}</div>
                      {b.lines.map((l, j) => (
                        <div key={j} className={`px-3 whitespace-pre-wrap ${ROW[l.op]}`}>
                          {l.op === " " ? "  " : `${l.op} `}
                          {l.text}
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              </div>
            )}
            {cycle?.replay && (
              <div className="flex flex-col gap-2">
                <div className={label}>{t("curator.replayed", { n: cycle.testSet.length })}</div>
                {verdict ? (
                  <div className="grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(170px,1fr))]">
                    <Measure name={t("curator.measure.caught")} before={`${verdict.armA}/${verdict.total}`} after={`${verdict.armB}/${verdict.total}`} note={t("curator.measure.more", { n: verdict.armB - verdict.armA })} />
                    <Measure
                      name={t("curator.measure.through")}
                      before={`${verdict.total - verdict.armA}/${verdict.total}`}
                      after={`${verdict.total - verdict.armB}/${verdict.total}`}
                      note={verdict.won ? t("curator.measure.won") : t("curator.measure.lost")}
                    />
                  </div>
                ) : (
                  <p className="m-0 text-sm text-ink-3">{t("curator.replay.waiting", { task: cycle.replay.mode === "hub" ? cycle.replay.taskId : "" })}</p>
                )}
                <p className="m-0 text-xs text-ink-3">{cycle.replay.mode === "hub" ? t("curator.replay.hub", { task: cycle.replay.taskId }) : t("curator.replay.sandbox")}</p>
              </div>
            )}
            {open && (
              <div className="mt-auto flex flex-wrap gap-2">
                {open.step === "capture" && (
                  <Button variant="primary" disabled={busy} onClick={() => step(open, "cluster", "curator.done.clustered")}>
                    {t("curator.cluster")}
                  </Button>
                )}
                {open.step === "cluster" && (
                  <Button variant="primary" disabled={busy} onClick={() => step(open, "replay", "curator.done.replayed")}>
                    {t("curator.replay")}
                  </Button>
                )}
                {manager && open.step === "replay" && (
                  <Button variant="primary" disabled={busy || !verdict} onClick={() => step(open, "approve", "curator.done.approved")}>
                    {t("curator.approve")}
                  </Button>
                )}
                {manager && (
                  <Button variant="ghost" disabled={busy} onClick={() => step(open, "reject", "curator.done.rejected")}>
                    {t("curator.reject")}
                  </Button>
                )}
                {manager && open.step !== "capture" && open.proposal && nextStrategy(open.proposal.strategy) && (
                  <Button variant="quiet" disabled={busy} onClick={() => step(open, "revise", "curator.done.revised")}>
                    {t("curator.revise")}
                  </Button>
                )}
                {!manager && open.step === "replay" && <p className="m-0 text-sm text-ink-3">{t("curator.needsCd")}</p>}
              </div>
            )}
            {!open && cycle && (
              <div className="mt-auto flex flex-wrap items-center gap-3">
                <p className={`m-0 text-sm ${STATUS[cycle.status].fg}`}>
                  {cycle.status === "approved"
                    ? cycle.applied
                      ? t("curator.closed.applied", { day: day(cycle.decidedAt) })
                      : t("curator.closed.appliedOld", { day: day(cycle.decidedAt) })
                    : cycle.status === "reverted"
                      ? t("curator.closed.reverted", { day: day(cycle.revertedAt) })
                      : t("curator.closed.rejected")}
                </p>
                {manager && cycle.status === "approved" && cycle.applied && (
                  <Button variant="ghost" size="sm" disabled={busy} onClick={() => step(cycle, "revert", "curator.done.reverted")}>
                    {t("curator.undo")}
                  </Button>
                )}
              </div>
            )}
          </section>

          {/* How each agent did, and what the next cycle watches. */}
          <aside aria-label={t("curator.agents")} className="flex min-w-0 flex-[1_1_300px] flex-col gap-4 p-[18px]">
            <div className="flex flex-col gap-2">
              <h3 className="m-0 text-sm font-semibold">{t("curator.agents")}</h3>
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr className={label}>
                    <th scope="col" className="py-1.5 text-left font-normal">
                      {t("curator.col.agent")}
                    </th>
                    <th scope="col" className="py-1.5 text-right font-normal">
                      {t("curator.col.kept")}
                    </th>
                    <th scope="col" className="py-1.5 text-right font-normal">
                      {t("curator.col.trend")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {(board?.kept ?? []).map((k) => (
                    <tr key={k.role} className="border-t border-line">
                      <td className="py-2">
                        <AgentName agent={AGENT_OF[k.role]} />
                      </td>
                      <td className="py-2 text-right font-mono" title={t("curator.keptOf", { kept: k.kept, judged: k.judged })}>
                        {pct(k.rate)}
                      </td>
                      <td className="py-2 text-right" style={{ color: `var(--${agentById(AGENT_OF[k.role]).color})` }}>
                        <span className="inline-flex justify-end">
                          <Spark trend={k.trend} label={t("curator.trendAria", { name: AGENT_NAMES[k.role], kept: pct(k.rate) })} />
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="m-0 text-xs text-ink-3">{t("curator.keptNote")}</p>
            </div>
            <div className="flex flex-col gap-2">
              <div className={label}>{t("curator.watching")}</div>
              {cycle ? (
                <p className="m-0 text-sm text-ink-2">{t("curator.watching.notes", { n: Math.max(0, cycle.signals.length - new Set(patterns.flatMap((p) => p.signalIds)).size) })}</p>
              ) : (
                <p className="m-0 text-sm text-ink-3">{t("curator.watching.none")}</p>
              )}
              {cycles.filter((c) => c !== cycle).length > 0 && (
                <ul className="m-0 flex list-none flex-col gap-1 p-0 text-xs text-ink-3">
                  {cycles
                    .filter((c) => c !== cycle)
                    .slice(0, 5)
                    .map((c) => (
                      <li key={c.id} className="flex justify-between gap-2">
                        <span>{day(c.createdAt)}</span>
                        <span className={STATUS[c.status].fg}>
                          {t(STATUS[c.status].key)}, {t("curator.patterns", { n: c.patterns.length })}
                        </span>
                      </li>
                    ))}
                </ul>
              )}
            </div>
            <p className="m-0 mt-auto text-xs text-ink-3">{board?.hubProject ? t("curator.footer") : t("curator.footer.noProject")}</p>
          </aside>
        </div>
      </div>
    </div>
  );
}

/** Agent names are product terms and stay the same in every locale. */
const AGENT_NAMES: Record<CrewRole, string> = {
  lead: "Lead",
  brand_guardian: "Brand Guardian",
  compliance: "Compliance",
  copywriter: "Copywriter",
  visual: "Visual",
  producer: "Producer",
};

function QuoteCard({ q }: { q: Quote }) {
  const t = useT();
  const href = q.campaignId ? `/create/${q.campaignId}${q.threadId ? `?thread=${q.threadId}` : ""}` : null;
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-line bg-panel-2 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        {href ? (
          <a href={href} className="text-signal-ink hover:text-ink">
            {t("curator.openThread")}
          </a>
        ) : (
          <span>{t("curator.noThread")}</span>
        )}
        {q.at !== null && <span>{day(q.at)}</span>}
        {q.agent && <AgentName agent={AGENT_OF[q.agent]} size={10} />}
      </div>
      {q.text !== null ? <p className="m-0 leading-relaxed">{q.text}</p> : <p className="m-0 text-ink-3 italic">{t(WITHHELD[q.withheld ?? "unavailable"])}</p>}
      <div className={`text-xs ${q.source === "return" ? "text-bad" : q.source === "run" ? "text-warn" : "text-ink-3"}`}>{t(SOURCE_TAG[q.source])}</div>
    </div>
  );
}

function Measure({ name, before, after, note }: { name: string; before: string; after: string; note: string }) {
  const t = useT();
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-line bg-panel-2 p-3">
      <div className="text-xs text-ink-3">{name}</div>
      <div className="flex items-baseline gap-2 font-mono">
        <span className="text-ink-2">{before}</span>
        <span className="text-xs text-ink-3">{t("curator.to")}</span>
        <span className="text-lg font-semibold">{after}</span>
      </div>
      <div className="text-xs text-ok">{note}</div>
    </div>
  );
}
