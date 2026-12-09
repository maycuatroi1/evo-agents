"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "@/components/create/api";
import { SpaceSelect, useSpace } from "@/components/studio/SpaceSelect";
import type { SpaceOption } from "@/components/studio/SpacePage";
import { AgentAvatar } from "@/components/ui/AgentMark";
import { Button } from "@/components/ui/Button";
import { Chip, ToggleChip, type ChipTone } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";
import { ruleRefusal, RULE_SCOPES, type Check, type DryOutcome, type DryRun, type OnViolation, type Role, type RuleAction, type RuleKind, type RuleScope, type RuleStatus, type RuleSubtype } from "@/lib/rules/model";

// Brand locks and rules of a space: the library with its filters on the left, and on the right the words anyone adds,
// Brand Guardian's translation into checks with its dry run on the 20 latest versions, and the Creative Director's
// approval that makes it bind.

interface Rule {
  id: string;
  kind: RuleKind;
  subtype: RuleSubtype;
  title: string;
  text: string;
  scope: RuleScope[];
  onViolation: OnViolation;
  status: RuleStatus;
  checks: Check[];
  assetIds: string[];
  translation: { mode: "hub" | "sandbox"; state: string; error?: string | null } | null;
  dryRun: DryRun | null;
  by: string | null;
  approver: string | null;
  blocks30: number;
  warns30: number;
  createdAt: string;
}

interface Library {
  rules: Rule[];
  assets: { id: string; name: string }[];
  role: Role;
  sandbox: boolean;
}

interface Asset {
  id: string;
  name: string;
  status: string;
}

// A dry-run tile: green for a pass, an outlined red or amber for a block or a warning, empty when nothing answered.
const TILE: Record<DryOutcome, string> = {
  pass: "bg-ok-soft",
  block: "bg-bad-soft outline-2 -outline-offset-2 outline-bad",
  warn: "bg-warn-soft outline-2 -outline-offset-2 outline-warn",
  unchecked: "border border-dashed border-line-2 bg-panel-2",
};

const KIND: Record<RuleKind, { mark: string; tile: string; key: MessageKey }> = {
  lock: { mark: "L", tile: "bg-signal-soft text-signal-ink", key: "rules.kind.lock" },
  rule: { mark: "R", tile: "bg-warn-soft text-warn", key: "rules.kind.rule" },
  claim: { mark: "C", tile: "bg-bad-soft text-bad", key: "rules.kind.claim" },
};

const STATUS: Record<RuleStatus, { key: MessageKey; fg: string }> = {
  translating: { key: "rules.status.translating", fg: "text-ink-3" },
  draft: { key: "rules.status.draft", fg: "text-warn" },
  pending: { key: "rules.status.pending", fg: "text-warn" },
  active: { key: "rules.status.active", fg: "text-ok" },
  rejected: { key: "rules.status.rejected", fg: "text-bad" },
  failed: { key: "rules.status.failed", fg: "text-bad" },
  retired: { key: "rules.status.retired", fg: "text-ink-3" },
};

const SUBTYPE: Record<RuleSubtype, MessageKey> = {
  logo: "rules.subtype.logo",
  palette: "rules.subtype.palette",
  type: "rules.subtype.type",
  safe_area: "rules.subtype.safe_area",
  banned_content: "rules.subtype.banned_content",
  banned_claims: "rules.subtype.banned_claims",
};

const SCOPE: Record<RuleScope, MessageKey> = {
  all: "rules.scope.all",
  kv: "rules.scope.kv",
  social: "rules.scope.social",
  storyboard: "rules.scope.storyboard",
  pr: "rules.scope.pr",
};

const DONE: Record<RuleAction, MessageKey> = {
  send: "rules.done.send",
  approve: "rules.done.approve",
  reject: "rules.done.reject",
  retire: "rules.done.retire",
  edit: "rules.done.edit",
};

const enforceTone = (v: OnViolation): ChipTone => (v === "block" ? "bad" : "warn");
const lbl = "text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-3";
const select = "h-[34px] rounded-[9px] border border-line-2 bg-panel px-2 text-[13px] text-ink";
const grid = "grid grid-cols-[minmax(0,2.4fr)_1fr_0.9fr_0.8fr_0.8fr] items-center gap-2.5";

export function RulesScreen({ spaces }: { spaces: SpaceOption[] }) {
  const t = useT();
  const { slug, setSlug } = useSpace(spaces);
  const [lib, setLib] = useState<Library | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState<string | null>(null);
  const [kind, setKind] = useState<RuleKind | "all">("all");
  const [scope, setScope] = useState<RuleScope | "any">("any");
  const [enforce, setEnforce] = useState<OnViolation | "any">("any");
  const [status, setStatus] = useState<RuleStatus | "any">("any");
  const [blocked, setBlocked] = useState(false);
  const [text, setText] = useState("");
  const [attached, setAttached] = useState<string[]>([]);
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      const out = await api<Library>(`/api/spaces/${slug}/rules`);
      setLib(out);
      setSel((cur) => cur ?? out.rules[0]?.id ?? null);
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug]);

  useEffect(() => {
    setSel(null);
    setEditing(null);
    setText("");
    setAttached([]);
    void load();
    if (slug) {
      api<{ assets: Asset[] }>(`/api/spaces/${slug}/assets`)
        .then((a) => setAssets(a.assets.filter((x) => x.status === "ready")))
        .catch(() => setAssets([]));
    }
  }, [slug, load]);

  const rules = useMemo(() => lib?.rules ?? [], [lib]);
  const selected = rules.find((r) => r.id === sel) ?? null;

  // A translation still running on the hub: read it again every few seconds until Brand Guardian answers.
  useEffect(() => {
    if (!selected || selected.status !== "translating") return;
    const timer = setInterval(() => {
      api<Rule>(`/api/rules/${selected.id}`)
        .then((r) => (r.status !== "translating" ? load() : undefined))
        .catch(() => undefined);
    }, 4000);
    return () => clearInterval(timer);
  }, [selected, load]);

  const shown = rules.filter(
    (r) =>
      (kind === "all" || r.kind === kind) &&
      (scope === "any" || r.scope.includes(scope) || r.scope.includes("all")) &&
      (enforce === "any" || r.onViolation === enforce) &&
      (status === "any" || r.status === status) &&
      (!blocked || r.blocks30 > 0),
  );
  const count = (k: RuleKind) => rules.filter((r) => r.kind === k && r.status === "active").length;
  const role = lib?.role ?? "viewer";
  const nameOf = (id: string) => lib?.assets.find((a) => a.id === id)?.name ?? assets.find((a) => a.id === id)?.name ?? id.slice(0, 8);

  async function act(run: () => Promise<Rule>, done: MessageKey) {
    setMessage("");
    setBusy(true);
    try {
      const r = await run();
      setSel(r.id);
      setMessage(t(done));
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    const words = text.trim();
    if (words.length < 3) return;
    const body = { text: words, assetIds: attached };
    void act(async () => {
      const r = editing
        ? await api<Rule>(`/api/rules/${editing}`, { method: "POST", body: { action: "edit", ...body } })
        : await api<Rule>(`/api/spaces/${slug}/rules`, { method: "POST", body });
      setText("");
      setAttached([]);
      setEditing(null);
      return r;
    }, editing ? "rules.done.edit" : "rules.done.add");
  }

  const step = (r: Rule, action: RuleAction) => act(() => api<Rule>(`/api/rules/${r.id}`, { method: "POST", body: { action } }), DONE[action]);
  const may = (r: Rule, action: RuleAction) => ruleRefusal(r, action, role) === null;

  return (
    <div className="mt-4 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <p className="m-0 max-w-prose flex-[1_1_320px] text-[13px] text-ink-2">{t("rules.lead")}</p>
        {spaces.length > 1 && <SpaceSelect spaces={spaces} value={slug} onChange={setSlug} />}
        <Chip mono>{t("rules.counts", { locks: count("lock"), rules: count("rule"), claims: count("claim") })}</Chip>
      </div>
      {lib?.sandbox && <p className="m-0 text-xs text-ink-3">{t("rules.sandbox")}</p>}
      <p role="status" aria-live="polite" className="m-0 min-h-[1em] text-[13px] text-ink-2">
        {message}
      </p>

      <div className="flex flex-wrap items-stretch overflow-hidden rounded-[var(--radius-card)] border border-line">
        <section aria-label={t("rules.library")} className="flex min-w-0 flex-[999_1_520px] flex-col gap-3 p-4">
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label={t("rules.filter.kind")}>
            {(["all", "lock", "rule", "claim"] as const).map((k) => (
              <ToggleChip key={k} pressed={kind === k} onClick={() => setKind(k)}>
                {t(k === "all" ? "rules.filter.all" : (`rules.filter.${k}` as MessageKey))}
              </ToggleChip>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-xs text-ink-3">
              {t("rules.col.scope")}
              <select className={select} value={scope} onChange={(e) => setScope(e.target.value as RuleScope | "any")}>
                <option value="any">{t("rules.filter.any")}</option>
                {RULE_SCOPES.filter((s) => s !== "all").map((s) => (
                  <option key={s} value={s}>
                    {t(SCOPE[s])}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-3">
              {t("rules.col.enforce")}
              <select className={select} value={enforce} onChange={(e) => setEnforce(e.target.value as OnViolation | "any")}>
                <option value="any">{t("rules.filter.any")}</option>
                <option value="block">{t("rules.enforce.block")}</option>
                <option value="warn">{t("rules.enforce.warn")}</option>
              </select>
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-3">
              {t("rules.col.status")}
              <select className={select} value={status} onChange={(e) => setStatus(e.target.value as RuleStatus | "any")}>
                <option value="any">{t("rules.filter.any")}</option>
                {(Object.keys(STATUS) as RuleStatus[]).map((s) => (
                  <option key={s} value={s}>
                    {t(STATUS[s].key)}
                  </option>
                ))}
              </select>
            </label>
            <ToggleChip pressed={blocked} onClick={() => setBlocked((b) => !b)}>
              {t("rules.filter.blocked30")}
            </ToggleChip>
          </div>

          <div role="table" aria-label={t("rules.library")} className="overflow-x-auto rounded-xl border border-line bg-panel">
            <div className="min-w-[640px]">
              <div role="row" className={`${grid} border-b border-line px-3.5 py-2.5`}>
                <span role="columnheader" className={lbl}>{t("rules.col.rule")}</span>
                <span role="columnheader" className={lbl}>{t("rules.col.scope")}</span>
                <span role="columnheader" className={lbl}>{t("rules.col.enforce")}</span>
                <span role="columnheader" className={lbl}>{t("rules.col.last30")}</span>
                <span role="columnheader" className={lbl}>{t("rules.col.status")}</span>
              </div>
              {shown.length === 0 && <p className="m-0 px-3.5 py-6 text-center text-[13px] text-ink-3">{rules.length ? t("rules.emptyFilter") : t("rules.empty")}</p>}
              {shown.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  role="row"
                  aria-pressed={sel === r.id}
                  onClick={() => setSel(r.id)}
                  className={`${grid} w-full cursor-pointer border-0 border-b border-line px-3.5 py-3 text-left transition-colors duration-150 last:border-b-0 hover:bg-hover ${sel === r.id ? "bg-panel-2" : "bg-transparent"}`}
                >
                  <span role="cell" className="flex min-w-0 items-center gap-2.5">
                    <span aria-hidden className={`flex h-[26px] w-[26px] flex-none items-center justify-center rounded-[7px] text-[11px] font-bold ${KIND[r.kind].tile}`}>
                      {KIND[r.kind].mark}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate text-[13px] font-semibold text-ink">{r.title}</span>
                      <span className="block text-[11.5px] text-ink-3">
                        <span className="sr-only">{t(KIND[r.kind].key)}, </span>
                        {r.by ?? t("rules.byUnknown")}
                      </span>
                    </span>
                  </span>
                  <span role="cell" className="text-xs text-ink-2">{r.scope.map((s) => t(SCOPE[s])).join(", ")}</span>
                  <span role="cell">
                    <Chip tone={enforceTone(r.onViolation)}>{t(r.onViolation === "block" ? "rules.enforce.block" : "rules.enforce.warn")}</Chip>
                  </span>
                  <span role="cell" className="font-mono text-xs text-ink-2">
                    {r.status === "active" ? t(r.onViolation === "block" ? "rules.blocks" : "rules.warns", { n: r.onViolation === "block" ? r.blocks30 : r.warns30 }) : r.dryRun ? t("rules.dryRunShort") : "-"}
                  </span>
                  <span role="cell" className={`text-xs ${STATUS[r.status].fg}`}>{t(STATUS[r.status].key)}</span>
                </button>
              ))}
            </div>
          </div>
        </section>

        <aside aria-label={t("rules.add")} className="flex min-w-0 flex-[1_1_440px] flex-col gap-3.5 border-l border-line bg-panel p-[18px]">
          <h2 className="m-0 font-serif text-[22px] font-medium">{t(editing ? "rules.editTitle" : "rules.add")}</h2>
          <form onSubmit={onSubmit} className="flex flex-col gap-1.5">
            <label htmlFor="rule-text" className={lbl}>
              {t("rules.say")}
            </label>
            <textarea
              id="rule-text"
              rows={3}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={t("rules.placeholder")}
              disabled={role === "viewer"}
              className="w-full resize-y rounded-[10px] border border-line-2 bg-panel-2 px-3 py-2.5 text-[13.5px] leading-normal text-ink placeholder:text-ink-3"
            />
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-ink-3">{t("rules.attach")}</span>
              {attached.map((id) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setAttached((a) => a.filter((x) => x !== id))}
                  aria-label={t("rules.detach", { name: nameOf(id) })}
                  className="inline-flex h-[26px] cursor-pointer items-center gap-1.5 rounded-full border border-line-2 bg-transparent px-2.5 text-xs font-medium text-ink hover:bg-hover"
                >
                  {nameOf(id)} <span aria-hidden>x</span>
                </button>
              ))}
              <select
                aria-label={t("rules.attachPick")}
                className="h-[26px] rounded-full border border-dashed border-line-2 bg-transparent px-2 text-xs text-ink-3"
                value=""
                disabled={role === "viewer" || assets.length === 0}
                onChange={(e) => e.target.value && setAttached((a) => (a.includes(e.target.value) || a.length >= 8 ? a : [...a, e.target.value]))}
              >
                <option value="">{assets.length ? t("rules.attachPick") : t("rules.noAssets")}</option>
                {assets
                  .filter((a) => !attached.includes(a.id))
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
              </select>
            </div>
            <div className="flex items-center gap-2">
              <span className="flex-1" />
              {editing && (
                <Button
                  size="sm"
                  onClick={() => {
                    setEditing(null);
                    setText("");
                    setAttached([]);
                  }}
                >
                  {t("rules.cancel")}
                </Button>
              )}
              <Button type="submit" variant="primary" size="sm" disabled={busy || role === "viewer" || text.trim().length < 3}>
                {t("rules.ask")}
              </Button>
            </div>
          </form>

          {selected && (
            <Guardian
              rule={selected}
              nameOf={nameOf}
              busy={busy}
              may={(a) => may(selected, a)}
              onStep={(a) => void step(selected, a)}
              onEdit={() => {
                setEditing(selected.id);
                setText(selected.text);
                setAttached(selected.assetIds);
              }}
            />
          )}
        </aside>
      </div>
    </div>
  );
}

function Guardian({ rule, nameOf, busy, may, onStep, onEdit }: { rule: Rule; nameOf: (id: string) => string; busy: boolean; may: (a: RuleAction) => boolean; onStep: (a: RuleAction) => void; onEdit: () => void }) {
  const t = useT();
  const d = rule.dryRun;
  const translating = rule.status === "translating";
  return (
    <div className="flex gap-2.5">
      <AgentAvatar agent="brand" />
      <div className="flex min-w-0 flex-1 flex-col gap-2.5 rounded-xl border border-line-2 p-3">
        <div className="text-[13px] leading-normal">
          <strong className="text-[12.5px]">Brand Guardian</strong>
          <br />
          {translating
            ? t("rules.g.translating")
            : rule.status === "failed"
              ? (rule.translation?.error ?? t("rules.g.failed"))
              : t("rules.g.intro", { kind: t(KIND[rule.kind].key), n: rule.checks.length, size: d?.items.length ?? 0 })}
        </div>
        <blockquote className="m-0 border-l-2 border-line-2 pl-2.5 text-[12.5px] text-ink-2">{rule.text}</blockquote>
        {!translating && rule.status !== "failed" && (
          <>
            <dl className="m-0 grid grid-cols-[104px_minmax(0,1fr)] gap-x-2.5 gap-y-[7px] text-[12.5px]">
              <dt className="text-ink-3">{t("rules.g.kind")}</dt>
              <dd className="m-0">
                {t(KIND[rule.kind].key)}, {t(SUBTYPE[rule.subtype])}
              </dd>
              {rule.assetIds.length > 0 && (
                <>
                  <dt className="text-ink-3">{t("rules.g.asset")}</dt>
                  <dd className="m-0 break-words">{rule.assetIds.map(nameOf).join(", ")}</dd>
                </>
              )}
              <dt className="text-ink-3">{t("rules.col.scope")}</dt>
              <dd className="m-0">{rule.scope.map((s) => t(SCOPE[s])).join(", ")}</dd>
              <dt className="text-ink-3">{t("rules.col.enforce")}</dt>
              <dd className={`m-0 font-semibold ${rule.onViolation === "block" ? "text-bad" : "text-warn"}`}>{t(rule.onViolation === "block" ? "rules.g.block" : "rules.g.warn")}</dd>
            </dl>
            <ol className="m-0 flex list-none flex-col gap-1.5 p-0">
              {rule.checks.map((c, i) => (
                <li key={i} className="flex items-start gap-2 text-[12.5px]">
                  <span className="font-mono text-signal-ink">{i + 1}</span>
                  <span className="leading-[1.45] text-ink-2">
                    {c.label}
                    {c.kind === "phrases_absent" && `: ${c.phrases.map((p) => `"${p}"`).join(", ")}`}
                    {c.kind === "kept_out" && ` (${t("rules.g.keptOut")})`}
                    {c.kind === "image" && ` (${t("rules.g.imageCheck")})`}
                    {c.kind === "figures_disclaimer" && `: ${t("rules.g.disclaimer")} ${c.disclaimers.map((p) => `"${p}"`).join(", ")}`}
                    {c.kind === "palette_match" && `: ${c.colors.join(", ")} (${t("rules.g.measured")})`}
                    {c.kind === "fonts_only" && `: ${c.fonts.join(", ")} (${t("rules.g.measured")})`}
                    {c.kind === "safe_margin" && `: ${Math.round(c.marginShare * 100)}% (${t("rules.g.measured")})`}
                  </span>
                </li>
              ))}
            </ol>
          </>
        )}
        {d && (
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center gap-2">
              <span className={`${lbl} flex-1`}>{t("rules.g.dryRun", { n: d.items.length })}</span>
              <span className="font-mono text-xs">
                <span className="text-ok">{t("rules.g.pass", { n: d.pass })}</span>, <span className="text-bad">{t("rules.g.wouldBlock", { n: d.block })}</span>
                {d.warn > 0 && (
                  <>
                    , <span className="text-warn">{t("rules.g.wouldWarn", { n: d.warn })}</span>
                  </>
                )}
              </span>
            </div>
            {d.items.length === 0 ? (
              <p className="m-0 text-xs text-ink-3">{t("rules.g.noVersions")}</p>
            ) : (
              <ul className="m-0 grid list-none grid-cols-10 gap-1 p-0">
                {d.items.map((it) => (
                  <li
                    key={it.versionId}
                    title={`${it.campaign}, ${it.format} v${it.version}: ${t(it.outcome === "block" ? "rules.g.tileBlock" : it.outcome === "warn" ? "rules.g.tileWarn" : it.outcome === "unchecked" ? "rules.g.tileUnchecked" : "rules.g.tilePass")}${it.detail ? `, ${it.detail}` : ""}`}
                    className={`aspect-[4/5] rounded-[4px] ${TILE[it.outcome]}`}
                  >
                    <span className="sr-only">
                      {it.campaign} {it.format} v{it.version}: {it.outcome}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {d.items
              .filter((i) => i.outcome === "block" || i.outcome === "warn")
              .slice(0, 3)
              .map((i) => (
                <p key={i.versionId} className="m-0 text-xs leading-[1.45] text-ink-3">
                  {i.campaign}, {i.format} v{i.version}: {i.detail}
                </p>
              ))}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex-[1_1_160px] text-xs text-ink-3">
            {rule.status === "active"
              ? t("rules.g.binding", { who: rule.approver ?? "-" })
              : rule.status === "pending"
                ? t("rules.g.withCd")
                : rule.status === "retired"
                  ? t("rules.g.retired")
                  : t("rules.g.bindsOnce")}
          </span>
          {may("edit") && (
            <Button size="sm" disabled={busy} onClick={onEdit}>
              {t("rules.edit")}
            </Button>
          )}
          {may("send") && (
            <Button size="sm" variant="primary" disabled={busy} onClick={() => onStep("send")}>
              {t("rules.send")}
            </Button>
          )}
          {may("reject") && (
            <Button size="sm" disabled={busy} onClick={() => onStep("reject")}>
              {t("rules.reject")}
            </Button>
          )}
          {may("approve") && (
            <Button size="sm" variant="primary" disabled={busy} onClick={() => onStep("approve")}>
              {t("rules.approve")}
            </Button>
          )}
          {may("retire") && (
            <Button size="sm" variant="danger" disabled={busy} onClick={() => onStep("retire")}>
              {t("rules.retire")}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
