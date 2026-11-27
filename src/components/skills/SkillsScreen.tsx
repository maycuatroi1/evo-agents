"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { api, ApiError } from "@/components/create/api";
import { SpaceSelect, useSpace } from "@/components/studio/SpaceSelect";
import type { SpaceOption } from "@/components/studio/SpacePage";
import { AgentAvatar, AgentShape } from "@/components/ui/AgentMark";
import { Button } from "@/components/ui/Button";
import { Chip, ToggleChip, type ChipTone } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { CREW_ROLES, type CrewRole } from "@/lib/crew/roles";
import { ROLE_AGENT } from "@/lib/crew/timeline";
import { agentById } from "@/lib/design/agents";
import type { MessageKey } from "@/lib/i18n";
import type { Finding } from "@/lib/skills/compliance";
import type { FileDiff } from "@/lib/skills/diff";
import type { EvalRun } from "@/lib/skills/evals";
import type { Manifest } from "@/lib/skills/format";
import { CATEGORIES } from "@/lib/skills/format";
import { passes, skillRefusal, type SkillAction, type SkillStatus, type VersionOrigin, type VersionStatus } from "@/lib/skills/model";
import type { Role } from "@/lib/rules/model";

// Skills for the crew: a space's library of Agent Skills on the left (its sources, Git pinned to a tag or an uploaded
// package, and the categories), the skills in the middle, and the one picked on the right: the agents that may use
// it, the context it reads mapped to the workspace, Compliance's review, its evals and an upstream update waiting for
// its diff. The authoring tab holds the drafts: the Curator's from the review history or a blank one, edited like a
// document, tried on a real brief, sent to Compliance and its evals, then approved by a Creative Director.

interface Source {
  id: string;
  kind: "git" | "upload" | "workspace";
  label: string;
  url: string | null;
  ref: string | null;
  commit: string | null;
  upstream: { tag: string; commit: string; checkedAt: string } | null;
  by: string | null;
}

interface Short {
  id: string;
  version: string;
  origin: VersionOrigin;
  status: VersionStatus;
  passed: number;
  total: number;
  score: number | null;
  blocked: boolean;
}

interface LibSkill {
  id: string;
  sourceId: string;
  name: string;
  description: string;
  category: string;
  status: SkillStatus;
  liveVersionId: string | null;
  agents: CrewRole[];
  live: Short | null;
  latest: Short | null;
}

interface Library {
  sources: Source[];
  skills: LibSkill[];
  role: Role;
  sandbox: boolean;
}

interface FileOf {
  path: string;
  encoding: "utf8" | "base64";
  content: string;
}

interface Version {
  id: string;
  version: string;
  origin: VersionOrigin;
  status: VersionStatus;
  ref: string | null;
  commit: string | null;
  files: FileOf[];
  reviewed: FileOf[] | null;
  compliance: { findings: Finding[]; blocked: boolean } | null;
  evals: EvalRun | null;
  trial: { state: string; brief: string; agent: CrewRole; output: string | null; error: string | null } | null;
  note: string | null;
  manifest: Manifest;
  author: string | null;
  approver: string | null;
  diffReviewer: string | null;
  diffReviewedAt: string | null;
  options: string[];
  hub: { version: number; sha256: string } | null;
  createdAt: string;
}

interface Detail {
  skill: LibSkill & { dir: string };
  source: Source;
  versions: Version[];
  diff: FileDiff[] | null;
  role: Role;
  sandbox: boolean;
  crew?: { blocked: string[]; failed: string[] } | null;
}

const lbl = "text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-3";
const input = "h-[34px] w-full rounded-[9px] border border-line-2 bg-panel-2 px-2.5 text-[13px] text-ink placeholder:text-ink-3";
const area = "w-full resize-y rounded-[10px] border border-line-2 bg-panel-2 px-3 py-2.5 text-[13px] leading-normal text-ink placeholder:text-ink-3";

const STATUS: Record<SkillStatus, { key: MessageKey; tone: ChipTone }> = {
  enabled: { key: "sk.status.enabled", tone: "ok" },
  in_review: { key: "sk.status.in_review", tone: "warn" },
  off: { key: "sk.status.off", tone: "neutral" },
};

const VSTATUS: Record<VersionStatus, { key: MessageKey; tone: ChipTone }> = {
  draft: { key: "sk.v.draft", tone: "neutral" },
  blocked: { key: "sk.v.blocked", tone: "bad" },
  evaluating: { key: "sk.v.evaluating", tone: "signal" },
  failed: { key: "sk.v.failed", tone: "bad" },
  ready: { key: "sk.v.ready", tone: "ok" },
  pending: { key: "sk.v.pending", tone: "warn" },
  rejected: { key: "sk.v.rejected", tone: "bad" },
  live: { key: "sk.v.live", tone: "ok" },
  superseded: { key: "sk.v.superseded", tone: "neutral" },
};

const FINDING: Record<Finding["kind"], { key: MessageKey; tone: ChipTone }> = {
  pass: { key: "sk.f.pass", tone: "ok" },
  changed: { key: "sk.f.changed", tone: "warn" },
  added: { key: "sk.f.added", tone: "signal" },
  blocked: { key: "sk.f.blocked", tone: "bad" },
};

const CAT: Record<string, MessageKey> = {
  strategy: "sk.cat.strategy",
  content: "sk.cat.content",
  paid: "sk.cat.paid",
  gtm: "sk.cat.gtm",
  compliance: "sk.cat.compliance",
  other: "sk.cat.other",
};

const ROLE_NAME = (r: CrewRole) => agentById(ROLE_AGENT[r]).name;
const pct = (n: number | null | undefined) => (n == null ? "-" : `${Math.round(n * 100)}%`);
const running = (v: Version | undefined) => !!v && (v.status === "evaluating" || v.trial?.state === "running");

export function SkillsScreen({ spaces }: { spaces: SpaceOption[] }) {
  const t = useT();
  const { slug, setSlug } = useSpace(spaces);
  const [tab, setTab] = useState<"library" | "author">("library");
  const [lib, setLib] = useState<Library | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      const out = await api<Library>(`/api/spaces/${slug}/skills`);
      setLib(out);
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, [slug]);

  const open = useCallback(async (id: string | null) => {
    setSel(id);
    if (!id) return setDetail(null);
    try {
      setDetail(await api<Detail>(`/api/skills/${id}`));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }, []);

  useEffect(() => {
    setSel(null);
    setDetail(null);
    void load();
  }, [slug, load]);

  // Evals and trials run on the hub: read the picked skill again every few seconds while one runs.
  useEffect(() => {
    if (!detail || !running(detail.versions[0])) return;
    const id = detail.skill.id;
    const timer = setInterval(() => {
      api<Detail>(`/api/skills/${id}`)
        .then((d) => {
          setDetail(d);
          if (!running(d.versions[0])) void load();
        })
        .catch(() => undefined);
    }, 4000);
    return () => clearInterval(timer);
  }, [detail, load]);

  async function run<T>(fn: () => Promise<T>, done?: MessageKey): Promise<T | null> {
    setMessage("");
    setBusy(true);
    try {
      const out = await fn();
      if (done) setMessage(t(done));
      return out;
    } catch (e) {
      setMessage(e instanceof ApiError && e.body.skipped ? `${e.message}: ${(e.body.skipped as { why: string }[]).map((s) => s.why).join("; ")}` : (e as Error).message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  const act = (id: string, action: SkillAction, extra: Record<string, unknown> = {}, done?: MessageKey) =>
    run(async () => {
      const d = await api<Detail>(`/api/skills/${id}`, { method: "POST", body: { action, ...extra } });
      setDetail(d);
      setSel(d.skill.id);
      await load();
      if (d.crew && (d.crew.blocked.length || d.crew.failed.length)) setMessage(t("sk.crewNotSynced"));
      return d;
    }, done);

  const role = lib?.role ?? "viewer";

  return (
    <div className="mt-4 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <p className="m-0 max-w-prose flex-[1_1_320px] text-[13px] text-ink-2">{t("sk.lead")}</p>
        {spaces.length > 1 && <SpaceSelect spaces={spaces} value={slug} onChange={setSlug} />}
        <div role="tablist" aria-label={t("page.skills")} className="flex gap-1.5">
          {(["library", "author"] as const).map((k) => (
            <ToggleChip key={k} role="tab" aria-selected={tab === k} pressed={tab === k} onClick={() => setTab(k)}>
              {t(k === "library" ? "sk.tab.library" : "sk.tab.author")}
            </ToggleChip>
          ))}
        </div>
      </div>
      {lib?.sandbox && <p className="m-0 text-xs text-ink-3">{t("sk.sandbox")}</p>}
      <p role="status" aria-live="polite" className="m-0 min-h-[1em] text-[13px] text-ink-2">
        {message}
      </p>

      {tab === "library" ? (
        <LibraryTab slug={slug} lib={lib} sel={sel} detail={detail} role={role} busy={busy} run={run} act={act} open={open} reload={load} />
      ) : (
        <AuthorTab slug={slug} lib={lib} role={role} busy={busy} run={run} act={act} open={open} detail={detail} reload={load} />
      )}
    </div>
  );
}

type Run = <T>(fn: () => Promise<T>, done?: MessageKey) => Promise<T | null>;
type Act = (id: string, action: SkillAction, extra?: Record<string, unknown>, done?: MessageKey) => Promise<Detail | null>;

function LibraryTab({ slug, lib, sel, detail, role, busy, run, act, open, reload }: { slug: string; lib: Library | null; sel: string | null; detail: Detail | null; role: Role; busy: boolean; run: Run; act: Act; open: (id: string | null) => Promise<void>; reload: () => Promise<void> }) {
  const t = useT();
  const [cat, setCat] = useState<string>("all");
  const [status, setStatus] = useState<SkillStatus | "all">("all");
  const [q, setQ] = useState("");
  const skills = useMemo(() => lib?.skills ?? [], [lib]);
  const shown = skills.filter((s) => (cat === "all" || s.category === cat) && (status === "all" || s.status === status) && (!q || `${s.name} ${s.description}`.toLowerCase().includes(q.toLowerCase())));
  const sourceOf = (id: string) => lib?.sources.find((s) => s.id === id);
  const pane = useRef<HTMLElement>(null);
  // On a phone the detail sits under the list: bring it into view when a skill is picked.
  useEffect(() => {
    if (sel && pane.current && pane.current.getBoundingClientRect().top > window.innerHeight) pane.current.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [sel, detail?.skill.id]);

  return (
    <div className="flex flex-wrap items-stretch overflow-hidden rounded-[var(--radius-card)] border border-line">
      <aside aria-label={t("sk.sources")} className="flex min-w-0 flex-[1_1_240px] flex-col gap-4 border-r border-line bg-panel p-4">
        <AddSource slug={slug} role={role} busy={busy} run={run} reload={reload} />
        <section className="flex flex-col gap-2">
          <h2 className={lbl}>{t("sk.sources")}</h2>
          {(lib?.sources ?? []).length === 0 && <p className="m-0 text-xs text-ink-3">{t("sk.noSources")}</p>}
          {(lib?.sources ?? []).map((s) => (
            <SourceCard key={s.id} source={s} count={skills.filter((k) => k.sourceId === s.id).length} role={role} busy={busy} run={run} reload={reload} />
          ))}
        </section>
        <section className="flex flex-col gap-1">
          <h2 className={lbl}>{t("sk.categories")}</h2>
          {["all", ...CATEGORIES].map((c) => (
            <button
              key={c}
              type="button"
              aria-pressed={cat === c}
              onClick={() => setCat(c)}
              className={`flex h-8 cursor-pointer items-center justify-between rounded-lg border-0 px-2.5 text-left text-[13px] hover:bg-hover ${cat === c ? "bg-panel-2 font-semibold text-ink" : "bg-transparent text-ink-2"}`}
            >
              <span>{t(c === "all" ? "sk.cat.all" : (CAT[c] ?? "sk.cat.other"))}</span>
              <span className="font-mono text-xs text-ink-3">{c === "all" ? skills.length : skills.filter((s) => s.category === c).length}</span>
            </button>
          ))}
        </section>
      </aside>

      <section aria-label={t("sk.list")} className="flex min-w-0 flex-[999_1_360px] flex-col gap-3 p-4">
        <input type="search" aria-label={t("sk.search")} placeholder={t("sk.search")} value={q} onChange={(e) => setQ(e.target.value)} className={input} />
        <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("sk.filterStatus")}>
          {(["all", "enabled", "in_review", "off"] as const).map((s) => (
            <ToggleChip key={s} pressed={status === s} onClick={() => setStatus(s)}>
              {t(s === "all" ? "sk.cat.all" : STATUS[s].key)} <span className="ml-1 font-mono text-xs text-ink-3">{s === "all" ? skills.length : skills.filter((k) => k.status === s).length}</span>
            </ToggleChip>
          ))}
        </div>
        {shown.length === 0 && <p className="m-0 py-6 text-center text-[13px] text-ink-3">{skills.length ? t("sk.emptyFilter") : t("sk.empty")}</p>}
        <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-2.5 p-0">
          {shown.map((s) => (
            <li key={s.id}>
              <button
                type="button"
                aria-pressed={sel === s.id}
                onClick={() => void open(s.id)}
                className={`flex h-full w-full cursor-pointer flex-col gap-2 rounded-xl border bg-panel p-3 text-left transition-shadow duration-150 hover:bg-hover ${sel === s.id ? "border-signal shadow-[0_0_0_3px_var(--signal-soft)]" : "border-line"}`}
              >
                <span className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate font-mono text-[13px] font-semibold text-ink">{s.name}</span>
                  <Chip tone={STATUS[s.status].tone}>{t(STATUS[s.status].key)}</Chip>
                </span>
                <span className="line-clamp-2 text-[12.5px] leading-[1.45] text-ink-2">{s.description}</span>
                <span className="mt-auto flex items-center gap-2 text-[11.5px] text-ink-3">
                  <span className="flex -space-x-1">
                    {s.agents.map((a) => (
                      <span key={a} className="flex h-5 w-5 items-center justify-center rounded-md border border-line bg-panel-2"><AgentShape agent={ROLE_AGENT[a]} size={10} /></span>
                    ))}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{sourceOf(s.sourceId)?.label}</span>
                  {s.latest && s.latest.id !== s.live?.id ? <span>{t(VSTATUS[s.latest.status].key)}</span> : s.live && <span className="font-mono">{s.live.version}</span>}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>

      <aside ref={pane} aria-label={t("sk.detail")} className="flex min-w-0 flex-[1_1_380px] flex-col gap-4 border-l border-line bg-panel p-[18px]">
        {detail && detail.skill.id === sel ? <SkillDetail d={detail} busy={busy} act={act} /> : <p className="m-0 text-[13px] text-ink-3">{t("sk.pick")}</p>}
      </aside>
    </div>
  );
}

function AddSource({ slug, role, busy, run, reload }: { slug: string; role: Role; busy: boolean; run: Run; reload: () => Promise<void> }) {
  const t = useT();
  const [mode, setMode] = useState<"git" | "upload">("git");
  const [url, setUrl] = useState("");
  const [ref, setRef] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const viewer = role === "viewer";

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const out = await run(async () => {
      if (mode === "git") return api<{ installed: unknown[] }>(`/api/spaces/${slug}/skills`, { method: "POST", body: { kind: "git", url: url.trim(), ref: ref.trim() } });
      const form = new FormData();
      form.set("package", file!);
      const res = await fetch(`/api/spaces/${slug}/skills`, { method: "POST", body: form });
      const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      if (!res.ok) throw new ApiError(res.status, typeof body.error === "string" ? body.error : `error ${res.status}`, body);
      return body as { installed: unknown[] };
    }, "sk.done.installed");
    if (out) {
      setUrl("");
      setRef("");
      setFile(null);
      await reload();
    }
  }

  return (
    <form onSubmit={(e) => void onSubmit(e)} className="flex flex-col gap-2" aria-label={t("sk.add")}>
      <h2 className="m-0 font-serif text-[19px] font-medium">{t("sk.add")}</h2>
      <div className="flex gap-1.5" role="group" aria-label={t("sk.add")}>
        <ToggleChip pressed={mode === "git"} onClick={() => setMode("git")}>
          {t("sk.add.git")}
        </ToggleChip>
        <ToggleChip pressed={mode === "upload"} onClick={() => setMode("upload")}>
          {t("sk.add.upload")}
        </ToggleChip>
      </div>
      {mode === "git" ? (
        <>
          <label className="flex flex-col gap-1">
            <span className={lbl}>{t("sk.add.url")}</span>
            <input className={input} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/lumen-labs/marketing-skills" disabled={viewer} inputMode="url" />
          </label>
          <label className="flex flex-col gap-1">
            <span className={lbl}>{t("sk.add.ref")}</span>
            <input className={`${input} font-mono`} value={ref} onChange={(e) => setRef(e.target.value)} placeholder="v2.13.5" disabled={viewer} />
          </label>
          <p className="m-0 text-[11.5px] leading-[1.45] text-ink-3">{t("sk.add.pinned")}</p>
        </>
      ) : (
        <>
          <label className="flex flex-col gap-1">
            <span className={lbl}>{t("sk.add.package")}</span>
            <input type="file" accept=".tar.gz,.tgz,.zip" onChange={(e) => setFile(e.target.files?.[0] ?? null)} disabled={viewer} className="text-[12.5px] text-ink-2 file:mr-2 file:rounded-lg file:border file:border-line-2 file:bg-transparent file:px-2 file:py-1 file:text-ink" />
          </label>
          <p className="m-0 text-[11.5px] leading-[1.45] text-ink-3">{t("sk.add.offline")}</p>
        </>
      )}
      <Button type="submit" variant="primary" size="sm" disabled={busy || viewer || (mode === "git" ? url.trim().length < 8 || !ref.trim() : !file)}>
        {t("sk.add.install")}
      </Button>
    </form>
  );
}

function SourceCard({ source, count, role, busy, run, reload }: { source: Source; count: number; role: Role; busy: boolean; run: Run; reload: () => Promise<void> }) {
  const t = useT();
  const where = source.kind === "git" ? `${source.url?.replace(/^https:\/\//, "")}@${source.ref}` : source.kind === "upload" ? t("sk.src.upload") : t("sk.src.workspace");
  const go = async (action: "check" | "fetch") => {
    const out = await run(() => api(`/api/skill-sources/${source.id}`, { method: "POST", body: { action } }), action === "check" ? "sk.done.checked" : "sk.done.fetched");
    if (out) await reload();
  };
  return (
    <div className="flex flex-col gap-1.5 rounded-xl border border-line p-2.5">
      <div className="flex items-center gap-2">
        <strong className="min-w-0 flex-1 truncate text-[13px]">{source.label}</strong>
        <span className="font-mono text-xs text-ink-3">{count}</span>
      </div>
      <span className="break-all font-mono text-[11px] text-ink-3">{where}</span>
      {source.kind === "git" && source.upstream && (
        <p className="m-0 text-[11.5px] leading-[1.45] text-warn">{t("sk.src.newer", { tag: source.upstream.tag, ref: source.ref ?? "" })}</p>
      )}
      {source.kind === "git" && role !== "viewer" && (
        <div className="flex gap-1.5">
          <Button size="sm" disabled={busy} onClick={() => void go("check")}>
            {t("sk.src.check")}
          </Button>
          {source.upstream && (
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void go("fetch")}>
              {t("sk.src.fetch", { tag: source.upstream.tag })}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

const may = (d: Detail, action: SkillAction, v: Version | null) => skillRefusal(d.skill, v, action, d.role) === null;

function SkillDetail({ d, busy, act }: { d: Detail; busy: boolean; act: Act }) {
  const t = useT();
  const live = d.versions.find((v) => v.id === d.skill.liveVersionId) ?? null;
  const latest = d.versions[0] ?? null;
  const shown = latest && latest.status !== "superseded" ? latest : live;
  const update = latest && latest.origin === "update" && latest.id !== live?.id ? latest : null;
  const [agents, setAgents] = useState<CrewRole[]>(d.skill.agents);
  useEffect(() => setAgents(d.skill.agents), [d.skill.agents]);
  const toggled = (r: CrewRole) => (agents.includes(r) ? agents.filter((a) => a !== r) : [...agents, r]);
  const viewer = d.role === "viewer";

  return (
    <>
      <div className="flex flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip tone={STATUS[d.skill.status].tone}>{t(STATUS[d.skill.status].key)}</Chip>
          {(live ?? shown) && <Chip mono>{(live ?? shown)!.version}</Chip>}
          <Chip>{d.source.label}</Chip>
        </div>
        <h2 className="m-0 break-all font-mono text-[19px] font-semibold">{d.skill.name}</h2>
        <h3 className={lbl}>{t("sk.when")}</h3>
        <p className="m-0 text-[13px] leading-[1.5] text-ink-2">{d.skill.description}</p>
      </div>

      <section className="flex flex-col gap-2">
        <h3 className={lbl}>{t("sk.agents")}</h3>
        <div className="flex flex-wrap gap-1.5">
          {CREW_ROLES.map((r) => {
            const on = agents.includes(r);
            return (
              <button
                key={r}
                type="button"
                aria-pressed={on}
                disabled={viewer || busy}
                onClick={() => {
                  const next = toggled(r);
                  setAgents(next);
                  void act(d.skill.id, "assign", { agents: next }, "sk.done.assigned");
                }}
                className={`inline-flex h-[34px] cursor-pointer items-center gap-1.5 rounded-full border px-2.5 text-[12.5px] font-medium disabled:cursor-not-allowed ${on ? "border-signal bg-signal-soft text-signal-ink" : "border-line-2 bg-transparent text-ink-2 hover:bg-hover"}`}
              >
                <AgentShape agent={ROLE_AGENT[r]} size={12} />
                {ROLE_NAME(r)}
                <span className="text-[11px] text-ink-3">{t(on ? "sk.on" : "sk.off")}</span>
              </button>
            );
          })}
        </div>
        {d.skill.status !== "enabled" && <p className="m-0 text-[11.5px] text-ink-3">{t("sk.agentsWhenOn")}</p>}
      </section>

      {shown?.reviewed && (
        <section className="flex flex-col gap-1.5">
          <h3 className={lbl}>{t("sk.context")}</h3>
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[12.5px]">
            {[
              [".agents/product-marketing.md", "sk.ctx.product"],
              [".agents/brand.md", "sk.ctx.brand"],
              ["references/workspace-rules.md", "sk.ctx.rules"],
            ].map(([file, key]) => (
              <li key={file} className="flex flex-wrap items-baseline gap-x-1.5">
                <code className="font-mono text-[11.5px] text-ink">{file}</code>
                <span className="text-ink-3">{t("sk.ctx.to")}</span>
                <span className="text-ink-2">{t(key as MessageKey)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {update && <UpdatePanel d={d} update={update} live={live} busy={busy} act={act} />}

      {shown && <Review v={shown} />}
      {shown && <Evals v={shown} />}

      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-[1_1_160px] text-xs text-ink-3">
          {live?.approver ? t("sk.approvedBy", { name: live.approver }) : shown?.origin === "draft" ? t("sk.draftInAuthor") : live ? t("sk.liveOnHub", { v: live.hub?.version ?? "-" }) : t("sk.notLive")}
        </span>
        {shown && shown.status === "ready" && shown.origin === "install" && may(d, "enable", shown) && (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void act(d.skill.id, "enable", { versionId: shown.id }, "sk.done.enabled")}>
            {t("sk.enable")}
          </Button>
        )}
        {!update && d.skill.status === "off" && live && may(d, "enable", null) && (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void act(d.skill.id, "enable", {}, "sk.done.enabled")}>
            {t("sk.turnOn")}
          </Button>
        )}
        {may(d, "disable", null) && !viewer && (
          <Button size="sm" variant="danger" disabled={busy} onClick={() => void act(d.skill.id, "disable", {}, "sk.done.disabled")}>
            {t("sk.disable")}
          </Button>
        )}
      </div>
    </>
  );
}

function UpdatePanel({ d, update, live, busy, act }: { d: Detail; update: Version; live: Version | null; busy: boolean; act: Act }) {
  const t = useT();
  const [show, setShow] = useState(false);
  return (
    <section className="flex flex-col gap-2 rounded-xl border border-warn bg-warn-soft p-3">
      <p className="m-0 text-[12.5px] leading-[1.5] text-ink">{t("sk.update", { next: update.version, cur: live?.version ?? "-" })}</p>
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={VSTATUS[update.status].tone}>{t(VSTATUS[update.status].key)}</Chip>
        {update.diffReviewer && <span className="text-xs text-ink-2">{t("sk.diffReviewedBy", { name: update.diffReviewer })}</span>}
        <span className="flex-1" />
        <Button size="sm" onClick={() => setShow((s) => !s)} aria-expanded={show}>
          {t(show ? "sk.hideDiff" : "sk.showDiff")}
        </Button>
        {!update.diffReviewedAt && may(d, "review_diff", update) && (
          <Button size="sm" disabled={busy} onClick={() => void act(d.skill.id, "review_diff", { versionId: update.id }, "sk.done.reviewed")}>
            {t("sk.markReviewed")}
          </Button>
        )}
        {may(d, "enable", update) && (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void act(d.skill.id, "enable", { versionId: update.id }, "sk.done.enabled")}>
            {t("sk.takeUpdate", { v: update.version })}
          </Button>
        )}
      </div>
      {show && d.diff && <DiffView diff={d.diff} />}
    </section>
  );
}

function DiffView({ diff }: { diff: FileDiff[] }) {
  const t = useT();
  if (diff.length === 0) return <p className="m-0 text-xs text-ink-3">{t("sk.noDiff")}</p>;
  return (
    <div className="flex flex-col gap-2">
      {diff.map((f) => (
        <figure key={f.path} className="m-0 overflow-hidden rounded-lg border border-line bg-panel">
          <figcaption className="flex items-center gap-2 border-b border-line px-2.5 py-1.5 font-mono text-[11.5px]">
            <span className="min-w-0 flex-1 truncate text-ink">{f.path}</span>
            <span className="text-ok">+{f.added}</span>
            <span className="text-bad">-{f.removed}</span>
          </figcaption>
          <pre className="m-0 max-h-[260px] overflow-auto p-0 font-mono text-[11.5px] leading-[1.5]">
            {f.lines.map((l, i) => (
              <div key={i} className={`whitespace-pre-wrap break-words px-2.5 ${l.op === "+" ? "bg-ok-soft text-ink" : l.op === "-" ? "bg-bad-soft text-ink" : "text-ink-3"}`}>
                <span aria-hidden className="select-none">{l.op} </span>
                <span className="sr-only">{l.op === "+" ? t("sk.diffAdded") : l.op === "-" ? t("sk.diffRemoved") : ""}</span>
                {l.text || " "}
              </div>
            ))}
          </pre>
        </figure>
      ))}
    </div>
  );
}

function Review({ v }: { v: Version }) {
  const t = useT();
  if (!v.compliance) return null;
  return (
    <section className="flex flex-col gap-1.5">
      <h3 className={lbl}>{t("sk.review")}</h3>
      <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
        {v.compliance.findings.map((f) => (
          <li key={f.code} className="flex items-start gap-2 text-[12.5px] leading-[1.45]">
            <span className="flex-none">
              <Chip tone={FINDING[f.kind].tone}>{t(FINDING[f.kind].key)}</Chip>
            </span>
            <span className="min-w-0 pt-1 text-ink-2">
              <strong className="font-semibold text-ink">{f.title}</strong>: {f.detail}
              {f.paths.length > 0 && f.kind !== "pass" && <span className="block break-all font-mono text-[11px] text-ink-3">{f.paths.slice(0, 6).join(", ")}</span>}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Evals({ v }: { v: Version }) {
  const t = useT();
  const e = v.evals;
  if (!e) return null;
  const state = e.state === "done" ? passes(e) ? t("sk.ev.passed") : (e.score ?? 0) >= e.threshold ? t("sk.ev.wsFailed") : t("sk.ev.under") : e.state === "failed" ? t("sk.ev.failed") : t(e.state === "grading" ? "sk.ev.grading" : "sk.ev.answering");
  return (
    <section className="flex flex-col gap-1.5">
      <div className="flex items-baseline gap-2">
        <h3 className={`${lbl} flex-1`}>{t("sk.evals")}</h3>
        <span className="font-mono text-[13px] font-semibold">{e.state === "done" ? `${e.passed}/${e.total}` : "..."}</span>
      </div>
      <p className="m-0 text-[12px] leading-[1.45] text-ink-2">
        {state}. {t("sk.ev.note", { threshold: pct(e.threshold), score: pct(e.score), grader: e.grader ?? t("sk.ev.defaultGrader") })}
        {e.error && <span className="block text-bad">{e.error}</span>}
      </p>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {e.cases.map((c) => (
          <li key={c.id} className="flex items-start gap-2 text-[12px] leading-[1.45]">
            <span className={`mt-0.5 flex-none font-mono text-[11px] ${c.pass === true ? "text-ok" : c.pass === false ? "text-bad" : "text-ink-3"}`}>{c.pass === true ? t("sk.ev.pass") : c.pass === false ? t("sk.ev.fail") : c.state === "failed" ? t("sk.ev.fail") : "..."}</span>
            <span className="min-w-0 text-ink-2">
              <span className="line-clamp-2">{c.prompt}</span>
              {c.reason && <span className="block text-[11.5px] text-ink-3">{c.reason}</span>}
            </span>
            {c.origin === "workspace" && (
              <span className="ml-auto flex-none text-[10.5px] text-ink-3">{t("sk.ev.workspace")}</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

// The authoring tab.

interface DraftRow {
  skill: LibSkill;
  version: Version;
}

function AuthorTab({ slug, lib, role, busy, run, act, open, detail, reload }: { slug: string; lib: Library | null; role: Role; busy: boolean; run: Run; act: Act; open: (id: string | null) => Promise<void>; detail: Detail | null; reload: () => Promise<void> }) {
  const t = useT();
  const [drafts, setDrafts] = useState<DraftRow[]>([]);
  const [agent, setAgent] = useState<CrewRole>("copywriter");
  const [blank, setBlank] = useState({ name: "", description: "" });
  const viewer = role === "viewer";

  const loadDrafts = useCallback(async () => {
    if (!slug) return;
    const out = await api<{ drafts: DraftRow[] }>(`/api/spaces/${slug}/skills/drafts`).catch(() => ({ drafts: [] }));
    setDrafts(out.drafts);
  }, [slug]);
  useEffect(() => void loadDrafts(), [loadDrafts, lib]);

  const current = detail && detail.versions[0]?.origin === "draft" ? detail : null;

  async function draft(body: Record<string, unknown>) {
    const out = await run(() => api<{ skill: LibSkill; patterns?: number }>(`/api/spaces/${slug}/skills/drafts`, { method: "POST", body }), "sk.done.drafted");
    if (out) {
      await reload();
      await loadDrafts();
      await open(out.skill.id);
    }
  }

  return (
    <div className="flex flex-wrap items-stretch overflow-hidden rounded-[var(--radius-card)] border border-line">
      <aside aria-label={t("sk.drafts")} className="flex min-w-0 flex-[1_1_260px] flex-col gap-4 border-r border-line bg-panel p-4">
        <section className="flex flex-col gap-2 rounded-xl border border-line-2 p-3">
          <div className="flex items-center gap-2">
            <AgentAvatar agent="lead" />
            <strong className="text-[13px]">{t("sk.curator")}</strong>
          </div>
          <p className="m-0 text-[12.5px] leading-[1.45] text-ink-2">{t("sk.curatorLead")}</p>
          <label className="flex flex-col gap-1">
            <span className={lbl}>{t("sk.forAgent")}</span>
            <select className={input} value={agent} onChange={(e) => setAgent(e.target.value as CrewRole)} disabled={viewer}>
              {CREW_ROLES.map((r) => (
                <option key={r} value={r}>
                  {ROLE_NAME(r)}
                </option>
              ))}
            </select>
          </label>
          <Button size="sm" variant="primary" disabled={busy || viewer} onClick={() => void draft({ mode: "curator", agent })}>
            {t("sk.curatorDraft")}
          </Button>
        </section>
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void draft({ mode: "blank", agent, ...blank }).then(() => setBlank({ name: "", description: "" }));
          }}
        >
          <h2 className="m-0 font-serif text-[19px] font-medium">{t("sk.newSkill")}</h2>
          <label className="flex flex-col gap-1">
            <span className={lbl}>{t("sk.name")}</span>
            <input className={`${input} font-mono`} value={blank.name} onChange={(e) => setBlank({ ...blank, name: e.target.value })} placeholder="branch-notice" disabled={viewer} />
          </label>
          <label className="flex flex-col gap-1">
            <span className={lbl}>{t("sk.when")}</span>
            <textarea rows={2} className={area} value={blank.description} onChange={(e) => setBlank({ ...blank, description: e.target.value })} disabled={viewer} />
          </label>
          <Button type="submit" size="sm" disabled={busy || viewer || !blank.name.trim() || blank.description.trim().length < 10}>
            {t("sk.startBlank")}
          </Button>
        </form>
        <section className="flex flex-col gap-1.5">
          <h2 className={lbl}>{t("sk.drafts")}</h2>
          {drafts.length === 0 && <p className="m-0 text-xs text-ink-3">{t("sk.noDrafts")}</p>}
          {drafts.map((r) => (
            <button
              key={r.version.id}
              type="button"
              aria-pressed={current?.skill.id === r.skill.id}
              onClick={() => void open(r.skill.id)}
              className={`flex cursor-pointer flex-col gap-1 rounded-lg border p-2 text-left hover:bg-hover ${current?.skill.id === r.skill.id ? "border-signal bg-panel-2" : "border-line bg-transparent"}`}
            >
              <span className="break-all font-mono text-[12.5px] font-semibold text-ink">{r.skill.name}</span>
              <span className={`text-[11.5px] ${VSTATUS[r.version.status].tone === "bad" ? "text-bad" : "text-ink-3"}`}>
                {t(VSTATUS[r.version.status].key)}, {r.version.version}
              </span>
            </button>
          ))}
        </section>
      </aside>
      <section aria-label={t("sk.editor")} className="flex min-w-0 flex-[999_1_420px] flex-col gap-4 p-[18px]">
        {current ? <DraftEditor key={current.versions[0]!.id + current.versions[0]!.status} d={current} busy={busy} act={act} /> : <p className="m-0 text-[13px] text-ink-3">{t("sk.pickDraft")}</p>}
      </section>
    </div>
  );
}

function DraftEditor({ d, busy, act }: { d: Detail; busy: boolean; act: Act }) {
  const t = useT();
  const v = d.versions[0]!;
  const [files, setFiles] = useState(() => (v.files.length ? v.files : [{ path: "SKILL.md", encoding: "utf8" as const, content: "" }]).map((f) => ({ path: f.path, content: f.content })));
  const [file, setFile] = useState("SKILL.md");
  const [brief, setBrief] = useState(v.trial?.brief ?? "");
  const [agent, setAgent] = useState<CrewRole>(v.trial?.agent ?? d.skill.agents[0] ?? "copywriter");
  const [note, setNote] = useState("");
  const dirty = JSON.stringify(files) !== JSON.stringify(v.files.map((f) => ({ path: f.path, content: f.content })));
  const editable = may(d, "edit", v);
  const cur = files.find((f) => f.path === file) ?? files[0]!;
  const tabs = files.map((f) => f.path);

  const save = () => act(d.skill.id, "edit", { versionId: v.id, files }, "sk.done.saved");

  return (
    <>
      <div className="flex flex-col gap-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip tone={VSTATUS[v.status].tone}>{t(VSTATUS[v.status].key)}</Chip>
          <Chip mono>{v.version}</Chip>
          {v.author && <span className="text-xs text-ink-3">{t("sk.by", { name: v.author })}</span>}
        </div>
        <h2 className="m-0 break-all font-mono text-[19px] font-semibold">{d.skill.name}</h2>
        <p className="m-0 text-[12.5px] leading-[1.45] text-ink-3">{t("sk.editorLead")}</p>
        {v.note && <p className="m-0 rounded-lg bg-bad-soft px-2.5 py-1.5 text-[12.5px] text-ink">{t("sk.sentBack", { note: v.note })}</p>}
      </div>

      <div className="flex flex-col gap-1.5">
        <div role="tablist" aria-label={t("sk.files")} className="flex flex-wrap gap-1.5">
          {tabs.map((p) => (
            <ToggleChip key={p} role="tab" aria-selected={file === p} pressed={file === p} onClick={() => setFile(p)} className="font-mono text-[12px]">
              {p}
            </ToggleChip>
          ))}
          {editable && !tabs.includes("evals/evals.json") && (
            <ToggleChip pressed={false} onClick={() => setFiles([...files, { path: "evals/evals.json", content: '{\n  "evals": []\n}\n' }])} className="text-[12px]">
              + evals/evals.json
            </ToggleChip>
          )}
        </div>
        <textarea
          aria-label={cur.path}
          rows={16}
          spellCheck={false}
          className={`${area} font-mono text-[12.5px]`}
          value={cur.content}
          readOnly={!editable}
          onChange={(e) => setFiles(files.map((f) => (f.path === cur.path ? { ...f, content: e.target.value } : f)))}
        />
        {editable && (
          <div className="flex justify-end">
            <Button size="sm" disabled={busy || !dirty} onClick={() => void save()}>
              {t("sk.save")}
            </Button>
          </div>
        )}
      </div>

      <section className="flex flex-col gap-2">
        <h3 className={lbl}>{t("sk.try")}</h3>
        <textarea rows={2} className={area} value={brief} onChange={(e) => setBrief(e.target.value)} placeholder={t("sk.tryPlaceholder")} readOnly={!may(d, "try", v)} />
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label={t("sk.forAgent")} className={`${input} w-auto`} value={agent} onChange={(e) => setAgent(e.target.value as CrewRole)}>
            {CREW_ROLES.map((r) => (
              <option key={r} value={r}>
                {t("sk.withDraft", { agent: ROLE_NAME(r) })}
              </option>
            ))}
          </select>
          <span className="flex-1" />
          <Button size="sm" disabled={busy || dirty || brief.trim().length < 10 || !may(d, "try", v) || d.sandbox} onClick={() => void act(d.skill.id, "try", { versionId: v.id, brief, agent }, "sk.done.trying")}>
            {t("sk.tryRun")}
          </Button>
        </div>
        {v.trial && (
          <div className="flex flex-col gap-1.5">
            {v.trial.state === "running" && <p className="m-0 text-xs text-ink-3">{t("sk.trying", { agent: ROLE_NAME(v.trial.agent) })}</p>}
            {v.trial.error && <p className="m-0 text-xs text-bad">{v.trial.error}</p>}
            {v.options.map((o, i) => (
              <div key={i} className="flex gap-2 rounded-lg border border-line p-2.5 text-[12.5px] leading-[1.5]">
                <span className="flex-none font-mono text-[11px] text-signal-ink">{i + 1}</span>
                <span className="min-w-0 whitespace-pre-wrap break-words text-ink">{o}</span>
                <span className="ml-auto flex-none font-mono text-[11px] text-ink-3">{o.length}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <Review v={v} />
      <Evals v={v} />

      <div className="flex flex-col gap-2 border-t border-line pt-3">
        <p className="m-0 text-[12px] leading-[1.45] text-ink-3">{t("sk.publishNote", { agent: ROLE_NAME(d.skill.agents[0] ?? "copywriter"), v: v.version })}</p>
        <div className="flex flex-wrap items-center gap-2">
          {may(d, "reject", v) && <input className={`${input} flex-[1_1_200px]`} aria-label={t("sk.note")} placeholder={t("sk.note")} value={note} onChange={(e) => setNote(e.target.value)} />}
          <span className="flex-1" />
          {may(d, "send", v) && (
            <Button size="sm" variant="primary" disabled={busy || dirty || d.sandbox} onClick={() => void act(d.skill.id, "send", { versionId: v.id }, "sk.done.sent")}>
              {t("sk.send")}
            </Button>
          )}
          {may(d, "reject", v) && (
            <Button size="sm" disabled={busy} onClick={() => void act(d.skill.id, "reject", { versionId: v.id, ...(note.trim() ? { note: note.trim() } : {}) }, "sk.done.rejected")}>
              {t("sk.reject")}
            </Button>
          )}
          {may(d, "approve", v) && (
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void act(d.skill.id, "approve", { versionId: v.id }, "sk.done.approved")}>
              {t("sk.approve")}
            </Button>
          )}
          {v.status === "pending" && !may(d, "approve", v) && <span className="text-xs text-warn">{t("sk.withCd")}</span>}
        </div>
      </div>
    </>
  );
}
