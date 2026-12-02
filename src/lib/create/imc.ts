import { z } from "zod";

// The IMC plan of the `imc-plan` SOP: the crew researches the market and the competitors on the web, proposes the
// channels, allocates the media budget and sets the KPIs, and the app assembles what each task answered into one
// structured plan, saved in the Research step's payload (`imcPlan`). Every market and competitor claim names at least
// one source; a claim without one is kept and marked `unsourced`, never dropped. The media budget is the campaign's
// spend on channels: it has nothing to do with the AI cost caps of the Budgets screen.

export const IMC_SOP = "imc-plan";

/** The tasks of the SOP whose answers make the plan, in the order the plan reads them. */
export const IMC_TASKS = ["research-market", "research-competitors", "channels", "budget", "kpis", "imc-plan"] as const;
export type ImcTask = (typeof IMC_TASKS)[number];

export const MAX_SOURCES = 60;
const MAX_ITEMS = 40;
const MAX_TEXT = 1200;

const Text = z.string().max(MAX_TEXT);
const Url = z
  .string()
  .max(2000)
  .refine((u) => {
    try {
      const p = new URL(u).protocol;
      return p === "https:" || p === "http:";
    } catch {
      return false;
    }
  }, "an http(s) URL");

export const SourceSchema = z.object({
  id: z.string().min(1).max(40),
  title: z.string().min(1).max(400),
  url: Url,
  /** Who published it: the outlet, the agency, the company. */
  publisher: z.string().max(200),
  /** When it was published, as the source gives it (ISO date when known). */
  date: z.string().max(40),
});
export type Source = z.infer<typeof SourceSchema>;

export const ClaimSchema = z.object({
  text: Text.min(1),
  /** The ids of the plan's sources it rests on. */
  sources: z.array(z.string()).max(20),
  /** No source of the plan backs it: shown marked, never dropped. */
  unsourced: z.boolean(),
});
export type Claim = z.infer<typeof ClaimSchema>;

export const CompetitorSchema = z.object({ name: z.string().min(1).max(200), positioning: Text, claims: z.array(ClaimSchema).max(MAX_ITEMS) });
export type Competitor = z.infer<typeof CompetitorSchema>;

export const ChannelSchema = z.object({ name: z.string().min(1).max(200), role: Text, phase: z.string().max(200) });
export type Channel = z.infer<typeof ChannelSchema>;

export const AllocationSchema = z.object({ channel: z.string().min(1).max(200), phase: z.string().max(200), amount: z.number().nonnegative() });

export const MediaBudgetSchema = z.object({
  total: z.number().nonnegative(),
  currency: z.string().min(1).max(12),
  allocations: z.array(AllocationSchema).max(MAX_ITEMS * 2),
});
export type MediaBudget = z.infer<typeof MediaBudgetSchema>;

export const KpiSchema = z.object({
  name: z.string().min(1).max(200),
  target: z.number(),
  unit: z.string().max(60),
  channel: z.string().max(200),
});
export type Kpi = z.infer<typeof KpiSchema>;

/** The plan as the Research step's payload keeps it. */
export const ImcPlanSchema = z.object({
  version: z.literal(1),
  summary: z.string().max(8000),
  sources: z.array(SourceSchema).max(MAX_SOURCES),
  market: z.array(ClaimSchema).max(MAX_ITEMS),
  competitors: z.array(CompetitorSchema).max(MAX_ITEMS),
  channels: z.array(ChannelSchema).max(MAX_ITEMS),
  budget: MediaBudgetSchema.nullable(),
  kpis: z.array(KpiSchema).max(MAX_ITEMS),
  /** The tasks whose answers it was assembled from. */
  from: z.array(z.string()).max(IMC_TASKS.length),
});
export type ImcPlan = z.infer<typeof ImcPlanSchema>;

/** The plan of a step payload, or null when there is none or it does not have the plan's shape. */
export function imcPlanOf(payload: Record<string, unknown> | null | undefined): ImcPlan | null {
  const got = ImcPlanSchema.safeParse(payload?.imcPlan);
  return got.success ? got.data : null;
}

// ---- what the crew is asked to answer -------------------------------------------------------------------------

const SOURCE_SHAPE = `"sources": [{"id": "s1", "title": "...", "url": "https://...", "publisher": "...", "date": "YYYY-MM-DD"}]`;
const CLAIM_SHAPE = `{"text": "...", "sources": ["s1"]}`;

/** How each task of the SOP answers: Markdown for the team, then one fenced json block the app reads. */
export const IMC_INSTRUCTIONS: Record<ImcTask, string> = {
  "research-market":
    "Research the market on the web: size and growth, audience behaviour, regulation and trends that bear on the brief. " +
    "Open each source you cite. Write your findings in Markdown, then end with one ```json block: " +
    `{${SOURCE_SHAPE}, "market": [${CLAIM_SHAPE}]}. Every claim names at least one source id; a claim you cannot source, say so with an empty list.`,
  "research-competitors":
    "Research the brand's main competitors on the web: their positioning, recent campaigns, channels and offers. " +
    "Open each source you cite. Write your analysis in Markdown, then end with one ```json block: " +
    `{${SOURCE_SHAPE}, "competitors": [{"name": "...", "positioning": "...", "claims": [${CLAIM_SHAPE}]}]}. Every claim names at least one source id.`,
  channels:
    "Propose the channels of the plan from the research: what each channel does for the objective and in which phase. " +
    'Write it in Markdown, then end with one ```json block: {"channels": [{"name": "...", "role": "...", "phase": "..."}]}.',
  budget:
    "Allocate the campaign's media budget (the spend on channels, from the brief) across the proposed channels and phases. " +
    'Write it in Markdown, then end with one ```json block: {"budget": {"total": 0, "currency": "VND", "allocations": [{"channel": "...", "phase": "...", "amount": 0}]}}. ' +
    "The allocations add up to the total.",
  kpis:
    "Set the KPIs of the plan: for each, its target as a number, its unit and the channel it measures. " +
    'Write them in Markdown, then end with one ```json block: {"kpis": [{"name": "...", "target": 0, "unit": "...", "channel": "..."}]}.',
  "imc-plan":
    "Assemble the IMC plan from the crew's work: the objective, the market and competitor insight, the channels, the media budget and the KPIs, in Markdown. " +
    'End with one ```json block: {"summary": "the plan in a few paragraphs of Markdown"}. ' +
    "Add a section of the plan to that block (market, competitors, channels, budget, kpis, with sources) only to correct what the crew answered.",
};

// ---- reading the answers --------------------------------------------------------------------------------------

const obj = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown, max = MAX_TEXT): string => (typeof v === "string" ? v.trim().slice(0, max) : typeof v === "number" ? String(v) : "");
function amount(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v !== "string") return null;
  const n = Number(v.replace(/[\s,_]/g, ""));
  return v.trim() && Number.isFinite(n) ? n : null;
}

/** The JSON object an answer ends with: its last fenced block that parses as an object, else the text from its first
 * `{` to its last `}`; null when there is none. */
export function answerJson(output: string): Record<string, unknown> | null {
  const fences = [...output.matchAll(/```(?:json|JSON)?[ \t]*\r?\n([\s\S]*?)```/g)].map((m) => m[1]!);
  for (const body of fences.reverse()) {
    const got = tryObject(body);
    if (got) return got;
  }
  const a = output.indexOf("{");
  const b = output.lastIndexOf("}");
  return a >= 0 && b > a ? tryObject(output.slice(a, b + 1)) : null;
}

function tryObject(text: string): Record<string, unknown> | null {
  try {
    const v: unknown = JSON.parse(text);
    return typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** The answer's Markdown, without its json block. */
export function answerProse(output: string): string {
  return output.replace(/```(?:json|JSON)?[ \t]*\r?\n[\s\S]*?```/g, "").trim();
}

/** The sources of the whole plan, one per URL, and each answer's own ids mapped to the plan's. */
class SourceBook {
  readonly list: Source[] = [];
  private byUrl = new Map<string, string>();

  /** Whether `id` is one of the plan's own ids. */
  has(id: string): boolean {
    return this.list.some((s) => s.id === id);
  }

  /** The answer's sources, added; answers its id map. A source without a title or an http(s) URL is left out. */
  add(raw: unknown[]): Map<string, string> {
    const local = new Map<string, string>();
    raw.forEach((r, i) => {
      const o = obj(r);
      const id = str(o.id, 40) || `#${i + 1}`;
      const candidate = { title: str(o.title, 400), url: str(o.url, 2000), publisher: str(o.publisher ?? o.source ?? o.outlet, 200), date: str(o.date ?? o.published, 40) };
      if (!candidate.title || !Url.safeParse(candidate.url).success) return;
      const key = candidate.url.replace(/[#?].*$/, "").replace(/\/+$/, "").toLowerCase();
      let global = this.byUrl.get(key);
      if (!global) {
        if (this.list.length >= MAX_SOURCES) return;
        global = `s${this.list.length + 1}`;
        this.byUrl.set(key, global);
        this.list.push({ id: global, ...candidate });
      }
      local.set(id, global);
    });
    return local;
  }
}

type Ids = (local: string) => string | undefined;

function claimsOf(raw: unknown, ids: Ids): Claim[] {
  const out: Claim[] = [];
  for (const r of arr(raw).slice(0, MAX_ITEMS)) {
    const o = typeof r === "string" ? { text: r } : obj(r);
    const text = str(o.text ?? o.claim ?? o.finding);
    if (!text) continue;
    const refs = arr(o.sources ?? o.source_ids ?? (o.source === undefined ? [] : [o.source])).map((x) => str(x, 40));
    const sources = [...new Set(refs.map((x) => ids(x)).filter((x): x is string => Boolean(x)))];
    out.push({ text, sources, unsourced: sources.length === 0 });
  }
  return out;
}

function competitorsOf(raw: unknown, ids: Ids): Competitor[] {
  return arr(raw)
    .slice(0, MAX_ITEMS)
    .map((r) => {
      const o = obj(r);
      return { name: str(o.name, 200), positioning: str(o.positioning ?? o.summary), claims: claimsOf(o.claims ?? o.findings, ids) };
    })
    .filter((c) => c.name);
}

function channelsOf(raw: unknown): Channel[] {
  return arr(raw)
    .slice(0, MAX_ITEMS)
    .map((r) => {
      const o = obj(r);
      return { name: str(o.name ?? o.channel, 200), role: str(o.role ?? o.purpose), phase: str(o.phase, 200) };
    })
    .filter((c) => c.name);
}

function budgetOf(raw: unknown): MediaBudget | null {
  const o = obj(raw);
  const allocations = arr(o.allocations)
    .slice(0, MAX_ITEMS * 2)
    .flatMap((r) => {
      const a = obj(r);
      const n = amount(a.amount);
      const channel = str(a.channel, 200);
      return channel && n !== null && n >= 0 ? [{ channel, phase: str(a.phase, 200), amount: n }] : [];
    });
  const total = amount(o.total) ?? (allocations.length ? allocations.reduce((s, a) => s + a.amount, 0) : null);
  if (total === null || total < 0) return null;
  return { total, currency: str(o.currency, 12).toUpperCase() || "VND", allocations };
}

function kpisOf(raw: unknown): Kpi[] {
  return arr(raw)
    .slice(0, MAX_ITEMS)
    .flatMap((r) => {
      const o = obj(r);
      const target = amount(o.target);
      const name = str(o.name ?? o.kpi, 200);
      return name && target !== null ? [{ name, target, unit: str(o.unit, 60), channel: str(o.channel, 200) }] : [];
    });
}

/** The plan, assembled from the answers of the SOP's tasks that are done (task key to output). A section the
 * `imc-plan` task gave replaces the one its own task answered; the sources of both stay. */
export function assembleImcPlan(outputs: Partial<Record<string, string | null>>): ImcPlan {
  const book = new SourceBook();
  const plan: ImcPlan = { version: 1, summary: "", sources: [], market: [], competitors: [], channels: [], budget: null, kpis: [], from: [] };
  for (const key of IMC_TASKS) {
    const output = outputs[key];
    if (typeof output !== "string" || !output.trim()) continue;
    const json = answerJson(output) ?? {};
    const local = book.add(arr(json.sources));
    // The plan's task may cite the sources the crew found before it by the plan's own ids.
    const ids: Ids = (x) => local.get(x) ?? (key === "imc-plan" && book.has(x) ? x : undefined);
    plan.from.push(key);
    if (key === "imc-plan") plan.summary = (str(json.summary, 8000) || answerProse(output)).slice(0, 8000);
    if (json.market !== undefined) plan.market = claimsOf(json.market, ids);
    if (json.competitors !== undefined) plan.competitors = competitorsOf(json.competitors, ids);
    if (json.channels !== undefined) plan.channels = channelsOf(json.channels);
    if (json.budget !== undefined) plan.budget = budgetOf(json.budget) ?? plan.budget;
    if (json.kpis !== undefined) plan.kpis = kpisOf(json.kpis);
  }
  plan.sources = book.list;
  return ImcPlanSchema.parse(plan);
}

/** The claims of the plan no source backs: the market's and each competitor's. */
export function unsourcedClaims(plan: ImcPlan): { where: string; text: string }[] {
  return [
    ...plan.market.filter((c) => c.unsourced).map((c) => ({ where: "market", text: c.text })),
    ...plan.competitors.flatMap((k) => k.claims.filter((c) => c.unsourced).map((c) => ({ where: k.name, text: c.text }))),
  ];
}

/** What the allocations add up to, and how far that is from the total. */
export function budgetCheck(b: MediaBudget): { allocated: number; gap: number } {
  const allocated = b.allocations.reduce((s, a) => s + a.amount, 0);
  return { allocated, gap: b.total - allocated };
}

// ---- the plan as a document ----------------------------------------------------------------------------------

export interface ImcLabels {
  title: string;
  summary: string;
  market: string;
  competitors: string;
  positioning: string;
  channels: string;
  channel: string;
  role: string;
  phase: string;
  budget: string;
  total: string;
  amount: string;
  share: string;
  unallocated: string;
  kpis: string;
  kpi: string;
  target: string;
  unit: string;
  sources: string;
  noSource: string;
  none: string;
}

export const IMC_LABELS_EN: ImcLabels = {
  title: "IMC plan",
  summary: "Summary",
  market: "Market",
  competitors: "Competitors",
  positioning: "Positioning",
  channels: "Channels",
  channel: "Channel",
  role: "Role",
  phase: "Phase",
  budget: "Media budget",
  total: "Total",
  amount: "Amount",
  share: "Share",
  unallocated: "Not allocated",
  kpis: "KPIs",
  kpi: "KPI",
  target: "Target",
  unit: "Unit",
  sources: "Sources",
  noSource: "no source",
  none: "None yet.",
};

/** Text that goes in a table cell or a list item: on one line, its pipes escaped. */
const cell = (s: string) => s.replace(/\s*\r?\n\s*/g, " ").replace(/\|/g, "\\|").trim() || "-";
const num = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 2 });

function cite(plan: ImcPlan, c: Claim, l: ImcLabels): string {
  if (c.unsourced) return `${cell(c.text)} **[${l.noSource}]**`;
  const refs = c.sources.map((id) => {
    const i = plan.sources.findIndex((s) => s.id === id);
    const s = plan.sources[i]!;
    return `[[${i + 1}]](${href(s.url)})`;
  });
  return `${cell(c.text)} ${refs.join("")}`;
}

/** A URL as a Markdown link target: encoded, its parentheses too, so the link ends where it should. */
function href(u: string): string {
  let raw = u;
  try {
    raw = decodeURI(u);
  } catch {
    // Keep it as written.
  }
  return encodeURI(raw).replace(/\(/g, "%28").replace(/\)/g, "%29");
}

const table = (head: string[], rows: string[][]) =>
  [`| ${head.join(" | ")} |`, `| ${head.map(() => "---").join(" | ")} |`, ...rows.map((r) => `| ${r.map(cell).join(" | ")} |`)].join("\n");

/** The plan as Markdown: its sections, tables for the channels, the budget and the KPIs, each claim with links to its
 * sources (or marked when it has none), and the numbered list of sources. */
export function imcMarkdown(plan: ImcPlan, opts: { title?: string; labels?: ImcLabels } = {}): string {
  const l = opts.labels ?? IMC_LABELS_EN;
  const out: string[] = [`# ${cell(opts.title ? `${l.title}: ${opts.title}` : l.title)}`];
  if (plan.summary) out.push(`## ${l.summary}`, plan.summary);
  out.push(`## ${l.market}`, plan.market.length ? plan.market.map((c) => `- ${cite(plan, c, l)}`).join("\n") : l.none);
  out.push(`## ${l.competitors}`);
  if (!plan.competitors.length) out.push(l.none);
  for (const k of plan.competitors) {
    out.push(`### ${cell(k.name)}`);
    if (k.positioning) out.push(`${l.positioning}: ${cell(k.positioning)}`);
    if (k.claims.length) out.push(k.claims.map((c) => `- ${cite(plan, c, l)}`).join("\n"));
  }
  out.push(`## ${l.channels}`, plan.channels.length ? table([l.channel, l.role, l.phase], plan.channels.map((c) => [c.name, c.role, c.phase])) : l.none);
  out.push(`## ${l.budget}`);
  if (plan.budget) {
    const b = plan.budget;
    const share = (n: number) => (b.total > 0 ? `${num((n / b.total) * 100)}%` : "-");
    out.push(`${l.total}: **${num(b.total)} ${cell(b.currency)}**`);
    if (b.allocations.length) out.push(table([l.channel, l.phase, `${l.amount} (${b.currency})`, l.share], b.allocations.map((a) => [a.channel, a.phase, num(a.amount), share(a.amount)])));
    const { gap } = budgetCheck(b);
    if (Math.abs(gap) > 0.005 * Math.max(1, b.total)) out.push(`${l.unallocated}: **${num(gap)} ${cell(b.currency)}**`);
  } else out.push(l.none);
  out.push(`## ${l.kpis}`, plan.kpis.length ? table([l.kpi, l.target, l.unit, l.channel], plan.kpis.map((k) => [k.name, num(k.target), k.unit, k.channel])) : l.none);
  out.push(
    `## ${l.sources}`,
    plan.sources.length
      ? plan.sources.map((s, i) => `${i + 1}. [${cell(s.title).replace(/[[\]]/g, "")}](${href(s.url)}), ${cell(s.publisher || "-")}, ${cell(s.date || "-")}`).join("\n")
      : l.none,
  );
  return `${out.join("\n\n")}\n`;
}

/** The file name an exported plan takes: `imc-plan-<campaign>.<ext>`, in ASCII. */
export function imcFileName(title: string, ext: "md" | "json"): string {
  const slug = title
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[đĐ]/g, "d")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  return `imc-plan${slug ? `-${slug}` : ""}.${ext}`;
}
