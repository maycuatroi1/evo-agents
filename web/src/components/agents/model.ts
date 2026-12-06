import { type Agent, type AgentCreate, type AgentEdit, type AgentPermissions, AXES, type Axis, axisRule } from "@/lib/agents";
import { COLOR, HANDLE, MAX_ALLOW, MAX_DESCRIPTION_CHARS, MAX_HANDLE_CHARS, MAX_INSTRUCTIONS_CHARS, MAX_NAME_CHARS, MAX_PACKS, MAX_STARTER_CHARS, MAX_STARTERS, normalizedItem, validItem } from "@/lib/agent-rules";

export type AxisDraft = { mode: "all" | "allowlist"; allow: string[] };
export type PackPin = { plugin: string; name: string; version: string };
export type AgentDraft = {
  handle: string;
  name: string;
  description: string;
  instructions: string;
  color: string | null;
  permissions: Record<Axis, AxisDraft>;
  packs: PackPin[];
  starters: string;
};

export type FieldProblem = "blank" | "pattern" | "long" | "line" | "project";
export type DraftProblems = {
  handle?: FieldProblem;
  name?: FieldProblem;
  description?: FieldProblem;
  instructions?: FieldProblem;
  color?: FieldProblem;
  packs?: "tooMany";
  starters?: "tooMany" | "long";
  axes: Partial<Record<Axis, "tooMany" | "item">>;
};

const chars = (text: string) => [...text].length;
const CONTROL = /[\u0000-\u001f\u007f]/;

function allAxes(): Record<Axis, AxisDraft> {
  const all = (): AxisDraft => ({ mode: "all", allow: [] });
  return { credential: all(), tool: all(), skill: all(), worker: all(), project: all(), model: all(), runtime: all(), environment: all() };
}

export function emptyDraft(): AgentDraft {
  return { handle: "", name: "", description: "", instructions: "", color: null, permissions: allAxes(), packs: [], starters: "" };
}

export function draftOf(agent: Agent): AgentDraft {
  const permissions = Object.fromEntries(
    AXES.map((axis) => {
      const rule = axisRule(agent.permissions, axis);
      return [axis, { mode: rule.mode, allow: rule.mode === "allowlist" ? [...(rule.allow ?? [])] : [] }];
    }),
  ) as Record<Axis, AxisDraft>;
  return {
    handle: agent.handle,
    name: agent.name,
    description: agent.description,
    instructions: agent.instructions,
    color: agent.color,
    permissions,
    packs: (agent.packs ?? []).map(({ plugin, name, version }) => ({ plugin, name, version })),
    starters: (agent.starters ?? []).join("\n"),
  };
}

export function startersOf(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function sameStarters(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((line, index) => line === b[index]);
}

export const packKey = (pin: Pick<PackPin, "plugin" | "name">) => `${pin.plugin}/${pin.name}`;

export function withPack(packs: readonly PackPin[], pin: PackPin): PackPin[] {
  const key = packKey(pin);
  return packs.some((other) => packKey(other) === key) ? packs.map((other) => (packKey(other) === key ? { ...pin } : other)) : [...packs, { ...pin }];
}

export function withoutPack(packs: readonly PackPin[], key: string): PackPin[] {
  return packs.filter((other) => packKey(other) !== key);
}

function samePacks(a: readonly PackPin[], b: readonly PackPin[]): boolean {
  return a.length === b.length && a.every((pin, index) => packKey(pin) === packKey(b[index]) && pin.version === b[index].version);
}

export function withItem(draft: AxisDraft, axis: Axis, item: string): AxisDraft {
  const value = normalizedItem(axis, item);
  if (!value || draft.allow.includes(value)) return draft;
  return { ...draft, allow: [...draft.allow, value] };
}

export function withoutItem(draft: AxisDraft, item: string): AxisDraft {
  return { ...draft, allow: draft.allow.filter((other) => other !== item) };
}

export function draftProblems(draft: AgentDraft, { creating, projects }: { creating: boolean; projects: readonly string[] }): DraftProblems {
  const problems: DraftProblems = { axes: {} };
  if (creating) {
    const handle = draft.handle.trim();
    if (!handle) problems.handle = "blank";
    else if (chars(handle) > MAX_HANDLE_CHARS) problems.handle = "long";
    else if (!HANDLE.test(handle)) problems.handle = "pattern";
    else if (projects.includes(handle)) problems.handle = "project";
  }
  const name = draft.name.trim();
  if (!name) problems.name = "blank";
  else if (chars(name) > MAX_NAME_CHARS) problems.name = "long";
  else if (CONTROL.test(name)) problems.name = "line";
  if (chars(draft.description) > MAX_DESCRIPTION_CHARS) problems.description = "long";
  if (chars(draft.instructions) > MAX_INSTRUCTIONS_CHARS) problems.instructions = "long";
  if (draft.color !== null && !COLOR.test(draft.color)) problems.color = "pattern";
  if (draft.packs.length > MAX_PACKS) problems.packs = "tooMany";
  const starters = startersOf(draft.starters);
  if (starters.length > MAX_STARTERS) problems.starters = "tooMany";
  else if (starters.some((line) => chars(line) > MAX_STARTER_CHARS)) problems.starters = "long";
  for (const axis of AXES) {
    const rule = draft.permissions[axis];
    if (rule.mode !== "allowlist") continue;
    if (rule.allow.length > MAX_ALLOW) problems.axes[axis] = "tooMany";
    else if (rule.allow.some((item) => !validItem(axis, item))) problems.axes[axis] = "item";
  }
  return problems;
}

export function hasProblems(problems: DraftProblems): boolean {
  const { axes, ...fields } = problems;
  return Object.values(fields).some(Boolean) || Object.values(axes).some(Boolean);
}

export function permissionsBody(permissions: Record<Axis, AxisDraft>): AgentPermissions {
  return Object.fromEntries(
    AXES.map((axis) => {
      const rule = permissions[axis];
      return [axis, rule.mode === "allowlist" ? { mode: "allowlist", allow: [...rule.allow] } : { mode: "all" }];
    }),
  ) as AgentPermissions;
}

export function sameAxis(left: AxisDraft, right: AxisDraft): boolean {
  if (left.mode !== right.mode) return false;
  return left.mode === "all" || (left.allow.length === right.allow.length && left.allow.every((item, index) => item === right.allow[index]));
}

function samePermissions(a: Record<Axis, AxisDraft>, b: Record<Axis, AxisDraft>): boolean {
  return AXES.every((axis) => sameAxis(a[axis], b[axis]));
}

export function createBody(draft: AgentDraft): AgentCreate {
  return {
    handle: draft.handle.trim(),
    name: draft.name.trim(),
    description: draft.description.trim(),
    instructions: draft.instructions.trim(),
    ...(draft.color ? { color: draft.color } : {}),
    permissions: permissionsBody(draft.permissions),
    ...(draft.packs.length ? { packs: draft.packs.map((pin) => ({ ...pin })) } : {}),
    ...(startersOf(draft.starters).length ? { starters: startersOf(draft.starters) } : {}),
  };
}

export function editBody(draft: AgentDraft, agent: Agent): AgentEdit | null {
  const before = draftOf(agent);
  const body: AgentEdit = {};
  // Compared trimmed, so text the CLI stored with a trailing line break is not a change by itself.
  const name = draft.name.trim();
  if (name !== before.name.trim()) body.name = name;
  const description = draft.description.trim();
  if (description !== before.description.trim()) body.description = description;
  if (draft.color && draft.color !== before.color) body.color = draft.color;
  const starters = startersOf(draft.starters);
  if (!sameStarters(starters, startersOf(before.starters))) body.starters = starters;
  if (!agent.is_default) {
    const instructions = draft.instructions.trim();
    if (instructions !== before.instructions.trim()) body.instructions = instructions;
    if (!samePermissions(draft.permissions, before.permissions)) body.permissions = permissionsBody(draft.permissions);
    if (!samePacks(draft.packs, before.packs)) body.packs = draft.packs.map((pin) => ({ ...pin }));
  }
  return Object.keys(body).length ? { ...body, if_version: agent.version } : null;
}

export type VersionChange = "name" | "description" | "instructions" | "color" | "avatar" | "starters" | Axis | "packs";

const SNAPSHOT_FIELDS = [
  ["name", "name"],
  ["description", "description"],
  ["instructions", "instructions"],
  ["color", "color"],
  ["avatar_sha256", "avatar"],
] as const;

function axisOf(body: Record<string, unknown>, axis: Axis): string {
  const permissions = body.permissions;
  const rule = typeof permissions === "object" && permissions !== null ? (permissions as Record<string, unknown>)[axis] : undefined;
  if (typeof rule !== "object" || rule === null) return "all";
  const { mode, allow } = rule as { mode?: unknown; allow?: unknown };
  return mode === "allowlist" ? `allowlist:${JSON.stringify(Array.isArray(allow) ? allow : [])}` : "all";
}

const packsOf = (body: Record<string, unknown>) => JSON.stringify(Array.isArray(body.packs) ? body.packs : []);
const startersIn = (body: Record<string, unknown>) => JSON.stringify(Array.isArray(body.starters) ? body.starters : []);

export function versionChanges(newer: Record<string, unknown>, older: Record<string, unknown>): VersionChange[] {
  const changes: VersionChange[] = SNAPSHOT_FIELDS.filter(([key]) => (newer[key] ?? null) !== (older[key] ?? null)).map(([, change]) => change);
  const packs: VersionChange[] = packsOf(newer) === packsOf(older) ? [] : ["packs"];
  if (startersIn(newer) !== startersIn(older)) changes.push("starters");
  return [...changes, ...AXES.filter((axis) => axisOf(newer, axis) !== axisOf(older, axis)), ...packs];
}
