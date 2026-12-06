import type { components } from "./api/schema";

export type RunOutput = components["schemas"]["RunOutput"];
export type OutputSource = RunOutput["source"];
export type OutputViewer = RunOutput["viewer"];
export type FileSource = OutputSource | "attached";
export type ViewedFile = Omit<RunOutput, "source" | "run_id" | "tool_call_id" | "interactive"> & {
  source: FileSource;
  interactive?: boolean;
};

export function isInteractiveAnswer(output: ViewedFile): boolean {
  return output.interactive === true && output.viewer === "html";
}

export const OUTPUT_SOURCES = ["sent", "tool", "outputs"] as const satisfies readonly OutputSource[];

const LINK = /^evo-output:sha256:([0-9a-f]{64})$/;

export function downloadHref(url: string): string {
  return `${url}${url.includes("?") ? "&" : "?"}download=true`;
}

export function baseName(name: string): string {
  return name.slice(name.lastIndexOf("/") + 1) || name;
}

export function extensionOf(name: string): string {
  const base = baseName(name);
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(dot + 1).toLowerCase() : "";
}

export type OutputLink = { sha256: string; name: string | null; mediaType: string | null; size: number | null };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function outputLinks(content: unknown, found: OutputLink[] = [], depth = 0): OutputLink[] {
  if (depth > 4) return found;
  if (Array.isArray(content)) {
    for (const item of content) outputLinks(item, found, depth + 1);
    return found;
  }
  if (!isRecord(content)) return found;
  if (content.type === "resource_link" && typeof content.uri === "string") {
    const match = LINK.exec(content.uri);
    if (match && !found.some((link) => link.sha256 === match[1])) {
      found.push({
        sha256: match[1],
        name: typeof content.name === "string" ? content.name : null,
        mediaType: typeof content.mimeType === "string" ? content.mimeType : null,
        size: typeof content.size === "number" ? content.size : null,
      });
    }
    return found;
  }
  if ("content" in content) outputLinks(content.content, found, depth + 1);
  return found;
}

export type TextKind = "markdown" | "json" | "csv" | "code" | "plain";

const CODE = new Set([
  "py", "ts", "tsx", "js", "jsx", "mjs", "cjs", "sh", "bash", "zsh", "go", "rs", "rb", "java", "kt", "swift", "c", "h",
  "cpp", "cs", "php", "sql", "yaml", "yml", "toml", "xml", "html", "htm", "css", "scss", "ini", "conf", "dockerfile",
  "tf", "lua", "r", "dart", "vue", "svelte", "diff", "patch",
]);

export function textKind(output: Pick<RunOutput, "name" | "media_type">): TextKind {
  const ext = extensionOf(output.name);
  const type = output.media_type;
  if (type === "text/markdown" || ext === "md" || ext === "markdown") return "markdown";
  if (type === "application/json" || type === "application/x-ndjson" || ext === "json" || ext === "jsonl" || ext === "ndjson") return "json";
  if (type === "text/csv" || type === "text/tab-separated-values" || ext === "csv" || ext === "tsv") return "csv";
  if (CODE.has(ext) || type.startsWith("text/x-") || type === "application/javascript" || type === "application/x-sh") return "code";
  return "plain";
}

export type SizeUnit = "byte" | "kilobyte" | "megabyte" | "gigabyte";

const UNITS: readonly SizeUnit[] = ["byte", "kilobyte", "megabyte", "gigabyte"];

export function byteParts(bytes: number): { value: number; unit: SizeUnit } {
  let step = 0;
  while (step < UNITS.length - 1 && bytes >= 1024 ** (step + 1)) step += 1;
  return { value: bytes / 1024 ** step, unit: UNITS[step] };
}
