import { designBriefInstructions, keyMessageInstructions } from "../create/direction";
import { FORMATS, sopOf, type FormatKey } from "../create/flow";
import { IMC_INSTRUCTIONS, IMC_SOP } from "../create/imc";
import type { CrewRole } from "./roles";

// The Lead's plan of a campaign: tasks, each for one crew agent, each waiting on the tasks it depends on. The plan
// comes from the campaign's SOP: what the SOP's formats need, in the order the C.R.E.A.T.E flow puts them. Tasks with
// no unfinished dependency between them run at the same time.

export interface PlanTask {
  key: string;
  title: string;
  role: CrewRole;
  dependsOn: string[];
  /** Locked until the angle scores PASS_MARK: the production steps of the flow. */
  needsAngle: boolean;
  format?: FormatKey;
  /** How the agent answers the task, added to its prompt: the shape the app reads back. */
  instructions?: string;
}

const formatLabel = (f: FormatKey) => FORMATS.find((x) => x.key === f)?.label ?? f;

/** The plan of a campaign of the given SOP. */
export function planCampaign(sop: string): PlanTask[] {
  if (sop === IMC_SOP) return planImc();
  const formats = [...(sopOf(sop)?.formats ?? ["kv"])] as FormatKey[];
  const visuals = formats.filter((f) => f !== "pr");
  const tasks: PlanTask[] = [
    { key: "brief", title: "Turn the brief into the crew's working brief", role: "lead", dependsOn: [], needsAngle: false },
    { key: "brand-review", title: "Check the brief against the brand brain", role: "brand_guardian", dependsOn: ["brief"], needsAngle: false },
    { key: "compliance-review", title: "Read the brief for legal and regulatory risk", role: "compliance", dependsOn: ["brief"], needsAngle: false },
    // The Translate step's documents: the key message, then a design brief for each visual format. The copy waits
    // for the key message and each visual for the design brief of its format.
    {
      key: "key-message",
      title: "Write the key message",
      role: "copywriter",
      dependsOn: ["brief", "brand-review"],
      needsAngle: true,
      instructions: keyMessageInstructions(),
    },
    {
      key: "copy",
      title: formats.includes("pr") ? "Write the copy and the PR text" : "Write the copy",
      role: "copywriter",
      dependsOn: ["brief", "brand-review", "key-message"],
      needsAngle: true,
    },
    ...visuals.map(
      (f): PlanTask => ({
        key: `design-brief-${f}`,
        title: `Write the design brief of the ${formatLabel(f)}`,
        role: "visual",
        dependsOn: ["brief", "brand-review", "key-message"],
        needsAngle: true,
        instructions: designBriefInstructions(f),
      }),
    ),
    ...visuals.map(
      (f): PlanTask => ({
        key: `visual-${f}`,
        title: `Design the ${formatLabel(f)}`,
        role: "visual",
        dependsOn: ["brief", "brand-review", `design-brief-${f}`],
        needsAngle: true,
        format: f,
      }),
    ),
  ];
  const made = ["copy", ...visuals.map((f) => `visual-${f}`)];
  tasks.push(
    { key: "compliance-final", title: "Clear the deliverables for publication", role: "compliance", dependsOn: made, needsAngle: false },
    { key: "produce", title: "Assemble the deliverables for the sign-off", role: "producer", dependsOn: ["compliance-final"], needsAngle: true },
  );
  return tasks;
}

/** The IMC plan's tasks: the Lead researches the market and the competitors on the web (its profile has the `web`
 * tool), proposes the channels and sets the KPIs, the Producer allocates the media budget, Compliance reads the brief,
 * and the Lead assembles the plan. Nothing waits on the angle: the plan comes before the creative work. */
function planImc(): PlanTask[] {
  const task = (key: keyof typeof IMC_INSTRUCTIONS, title: string, role: CrewRole, dependsOn: string[]): PlanTask => ({
    key,
    title,
    role,
    dependsOn,
    needsAngle: false,
    instructions: IMC_INSTRUCTIONS[key],
  });
  return [
    { key: "brief", title: "Turn the brief into the crew's working brief", role: "lead", dependsOn: [], needsAngle: false },
    task("research-market", "Research the market on the web, with sources", "lead", ["brief"]),
    task("research-competitors", "Analyse the competitors on the web, with sources", "lead", ["brief"]),
    { key: "compliance-review", title: "Read the brief for legal and regulatory risk", role: "compliance", dependsOn: ["brief"], needsAngle: false },
    task("channels", "Propose the channels and the role of each", "lead", ["research-market", "research-competitors"]),
    task("budget", "Allocate the media budget across channels and phases", "producer", ["brief", "channels"]),
    task("kpis", "Set the KPIs of each channel", "lead", ["channels", "budget"]),
    task("imc-plan", "Assemble the IMC plan", "lead", ["research-market", "research-competitors", "compliance-review", "channels", "budget", "kpis"]),
  ];
}

/** Why a plan cannot run, or null: an unknown dependency, a key twice, or a cycle. */
export function validatePlan(tasks: { key: string; dependsOn: string[] }[]): string | null {
  const keys = new Set<string>();
  for (const t of tasks) {
    if (keys.has(t.key)) return `the task ${t.key} is planned twice`;
    keys.add(t.key);
  }
  for (const t of tasks) for (const d of t.dependsOn) if (!keys.has(d)) return `${t.key} depends on ${d}, which is not planned`;
  const deps = new Map(tasks.map((t) => [t.key, t.dependsOn]));
  const seen = new Map<string, "visiting" | "done">();
  const visit = (k: string, path: string[]): string | null => {
    if (seen.get(k) === "done") return null;
    if (seen.get(k) === "visiting") return `the plan has a cycle: ${[...path, k].join(" > ")}`;
    seen.set(k, "visiting");
    for (const d of deps.get(k) ?? []) {
      const bad = visit(d, [...path, k]);
      if (bad) return bad;
    }
    seen.set(k, "done");
    return null;
  };
  for (const t of tasks) {
    const bad = visit(t.key, []);
    if (bad) return bad;
  }
  return null;
}

/** The pending tasks whose every dependency is done, in plan order. */
export function readyTasks<T extends { key: string; dependsOn: string[]; status: string }>(tasks: T[]): T[] {
  const done = new Set(tasks.filter((t) => t.status === "done").map((t) => t.key));
  return tasks.filter((t) => t.status === "pending" && t.dependsOn.every((d) => done.has(d)));
}

/** The given tasks and every task that depends on them, directly or not. */
export function downstream(tasks: { key: string; dependsOn: string[] }[], roots: string[]): Set<string> {
  const out = new Set(roots);
  let grew = true;
  while (grew) {
    grew = false;
    for (const t of tasks) {
      if (!out.has(t.key) && t.dependsOn.some((d) => out.has(d))) {
        out.add(t.key);
        grew = true;
      }
    }
  }
  return out;
}
