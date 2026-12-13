import type { Route } from "next";

import { type FeatureId, type Features, featureOn } from "@/lib/hub-settings";
import { pluginPageHref } from "@/lib/plugin-queries";
import { type ProjectSetup, type SetupFeature, setupReady } from "@/lib/project-setup";

export type SetupStep = {
  id: SetupFeature;
  feature?: FeatureId;
  href?: (project: string) => Route;
  commands?: (project: string) => string[];
};

const page = (segment: string) => (project: string) => `/p/${encodeURIComponent(project)}/${segment}` as Route;

export const SETUP_STEPS: readonly SetupStep[] = [
  { id: "srs", feature: "srs", href: (project) => pluginPageHref(project, "srs", "documents") },
  { id: "merge_queue", href: page("merge-queue/policy") },
  { id: "releases", commands: (project) => [`evo-agents hub release set --project ${project}`] },
  { id: "cron_jobs", href: page("cron-jobs") },
  { id: "browser", href: page("browser") },
  { id: "curator", feature: "curator", href: page("curator/charter?edit=1") },
  { id: "goals", commands: (project) => [`evo-agents hub goal set REF --project ${project}`] },
  { id: "problems", href: page("problems") },
  { id: "opportunities", href: page("opportunities") },
  {
    id: "signals",
    commands: (project) => [
      `evo-agents hub signal keys add KEY --kind KIND --project ${project}`,
      `evo-agents hub signal ingest create NAME --project ${project}`,
    ],
  },
  { id: "rules", commands: (project) => [`evo-agents hub rule set CODE --project ${project}`] },
  { id: "skills", commands: (project) => [`evo-agents hub skills publish DIR --scope project:${project}`] },
  { id: "memories", commands: () => ["evo-agents hub memory push"] },
  { id: "plans", commands: (project) => [`evo-agents hub plan import HARNESS_ROOT --project ${project}`] },
  { id: "kg", feature: "kg", commands: (project) => [`evo-agents hub kg push --project ${project}`] },
];

export const MACHINE_COMMANDS: readonly { id: "backfill" | "kgHealth"; command: (project: string) => string }[] = [
  { id: "backfill", command: (project) => `evo-agents hub sessions backfill --project ${project}` },
  { id: "kgHealth", command: (project) => `evo-agents hub kg health --project ${project}` },
];

export type PendingStep = { step: SetupStep; off: boolean };

export function pendingSteps(setup: ProjectSetup | undefined, features: Features | undefined, project: string): PendingStep[] {
  if (!setup) return [];
  return SETUP_STEPS.flatMap((step) => {
    const off = step.feature !== undefined && !featureOn(features, step.feature, project);
    return off || !setupReady(setup, step.id) ? [{ step, off }] : [];
  });
}
