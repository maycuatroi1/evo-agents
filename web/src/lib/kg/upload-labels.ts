import type { Project } from "@/lib/api/client";

export const NEW_PROJECT_LEVELS = ["public", "internal", "customer", "secret"] as const;
export const NEW_PROJECT_LEVEL = "internal";

export type UploadLevels =
  | { kind: "levels"; levels: string[]; preset: string }
  | { kind: "no-hub-sink" }
  | { kind: "not-writer" };

const WRITERS = new Set(["writer", "admin"]);

function defaultLevel(project: Project): string | null {
  const level = (project.default_label as { level?: unknown } | null)?.level;
  return typeof level === "string" ? level : null;
}

export function uploadLevels(project: Project): UploadLevels {
  if (!project.role || !WRITERS.has(project.role)) return { kind: "not-writer" };
  const hub = project.sinks.find((sink) => sink.kind === "hub");
  const top = hub ? project.levels.indexOf(hub.clearance.level) : -1;
  if (top < 0) return { kind: "no-hub-sink" };
  const levels = project.levels.slice(0, top + 1);
  const preferred = defaultLevel(project);
  const preset = preferred && levels.includes(preferred) ? preferred : levels[levels.length - 1];
  return { kind: "levels", levels, preset };
}
