import { z } from "zod";

// The six agents of a brand space's crew. A role says what the agent does and the most its hub profile may use, its
// permission ceiling; a preset's crew.json may rename an agent, add to its instructions and narrow or name its tools
// and models, never add an axis the role keeps closed.

export const CREW_ROLES = ["lead", "brand_guardian", "compliance", "copywriter", "visual", "producer"] as const;
export type CrewRole = (typeof CREW_ROLES)[number];

/** The eight axes of a hub agent profile's permissions (docs/hub.md, Agent profiles). */
export const AXES = ["credential", "tool", "skill", "worker", "project", "model", "runtime", "environment"] as const;
export type Axis = (typeof AXES)[number];
export type AxisRule = { mode: "all"; allow: string[] } | { mode: "allowlist"; allow: string[] };
export type Permissions = Record<Axis, AxisRule>;

export interface RoleDefault {
  /** The handle's suffix: `<space>-<slug>`. */
  slug: string;
  name: string;
  description: string;
  instructions: string;
  /** The tool words of the ceiling: read, edit, bash, web, agent, mcp:<server>. */
  tools: string[];
}

export const ROLE_DEFAULTS: Record<CrewRole, RoleDefault> = {
  lead: {
    slug: "lead",
    name: "Lead",
    description: "Plans the campaign as tasks, hands each to the crew, researches the market on the web and keeps the brief whole.",
    instructions:
      "You lead a creative crew. Break the brief into the tasks the plan names, keep each agent to its task, and answer with what you decided and why. When you research, cite each finding with its source: title, URL, publisher and date.",
    tools: ["read", "web", "agent"],
  },
  brand_guardian: {
    slug: "brand-guardian",
    name: "Brand Guardian",
    description: "Holds every output to the brand brain: voice, banned terms and the leadership standards.",
    instructions: "Check the work against the brand brain you are given. Name each breach with the rule it breaks and a fix.",
    tools: ["read"],
  },
  compliance: {
    slug: "compliance",
    name: "Compliance",
    description: "Reads the work for legal and regulatory risk before anything is published.",
    instructions: "Flag every claim, disclosure or wording that is a legal or regulatory risk, with the reason and a safe rewrite.",
    tools: ["read"],
  },
  copywriter: {
    slug: "copywriter",
    name: "Copywriter",
    description: "Writes the campaign's copy in the brand's voice, from the approved angle.",
    instructions: "Write the copy the task asks for, in the brand's voice, from the angle in the brief. Give each piece its format.",
    tools: ["read"],
  },
  visual: {
    slug: "visual",
    name: "Visual",
    description: "Turns the angle into key visuals, social frames and storyboards.",
    instructions: "Describe the visual the task asks for: composition, colour, type, and the prompt a generator takes.",
    tools: ["read", "web"],
  },
  producer: {
    slug: "producer",
    name: "Producer",
    description: "Assembles the deliverables of every format and readies them for the sign-off.",
    instructions: "Assemble the deliverables the earlier tasks made into one package per format, with what is still missing.",
    tools: ["read"],
  },
};

/** The Curator, the crew's seventh agent: it reads the space's history, never writes the work, and its hub profile
 * runs the replays of its proposals (src/lib/curator). */
export const CURATOR_DEFAULT: RoleDefault = {
  slug: "curator",
  name: "Curator",
  description: "Reads the space's thread history, finds what reviewers keep returning and replays a fix on that work.",
  instructions:
    "You curate a creative crew. Judge a proposed change of the brand's guidance against work reviewers returned: say for each item whether the guidance would have caught the problem before review, and report the counts you are asked for.",
  tools: ["read"],
};

const RoleOverride = z.object({
  name: z.string().min(1).max(80).optional(),
  description: z.string().max(1000).optional(),
  /** Added after the role's own instructions. */
  instructions: z.string().max(6000).optional(),
  /** Narrows the role's tools: only words the role has stay. */
  tools: z.array(z.string().min(1)).optional(),
  models: z.array(z.string().min(1)).optional(),
});
export type RoleOverride = z.infer<typeof RoleOverride>;

const Roles = z.partialRecord(z.enum(CREW_ROLES), RoleOverride);

/** presets/<preset>/crew.json: the crew every brand space of the preset gets, and what one brand changes in it. */
export const CrewPresetSchema = z.object({
  /** The models the crew's profiles allow, the first one the hub runtime's; none: the profile allows every model. */
  models: z.array(z.string().min(1)).default([]),
  /** The most one run of the crew may spend, in USD, the usage of its hub runs added up; none: no cap. */
  runCapUsd: z.number().positive().max(100000).optional(),
  roles: Roles.default({}),
  brands: z.record(z.string(), z.object({ roles: Roles.default({}) })).default({}),
});
export type CrewPreset = z.infer<typeof CrewPresetSchema>;
