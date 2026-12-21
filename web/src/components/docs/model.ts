import { SLUG, versionParam } from "@/lib/doc-rules";

export { SLUG, versionParam };
export const IMAGE_NAME = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}(\/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}){0,4}$/;
export const MAX_TITLE = 300;
export const MAX_BODY = 500_000;
export const MAX_SUMMARY = 500;
export const MAX_FOLDER = 200;
export const MAX_IMAGES = 100;
export const MAX_IMAGE_BYTES = 10 * 1024 * 1024;
export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"] as const;

export type Viewer = { login: string; role: "reader" | "writer" | "admin" | null };

export function canWrite(viewer: Viewer | null): boolean {
  return viewer?.role === "writer" || viewer?.role === "admin";
}

export function canArchive(viewer: Viewer | null): boolean {
  return viewer?.role === "admin";
}

export function imageKey(src: string): string | null {
  if (!src || /^[A-Za-z][A-Za-z0-9+.-]*:/.test(src) || src.startsWith("/") || src.startsWith("#")) return null;
  let decoded: string;
  try {
    decoded = decodeURIComponent(src);
  } catch {
    return null;
  }
  return decoded
    .split("/")
    .filter((part) => part !== "." && part !== "")
    .join("/");
}

export function imageResolver(images: readonly { name: string; url: string }[]): (src: string) => string | null {
  const urls = new Map(images.map((image) => [image.name, image.url]));
  return (src) => {
    const key = imageKey(src);
    return key === null ? null : (urls.get(key) ?? null);
  };
}

const IMAGE_SOURCE = /!\[[^\]]*\]\(\s*(<[^>\n]*>|[^\s)]+)/g;

export function shownImages(body: string, known: ReadonlySet<string>): string[] {
  const found: string[] = [];
  for (const match of body.matchAll(IMAGE_SOURCE)) {
    const raw = match[1].startsWith("<") ? match[1].slice(1, -1) : match[1];
    const key = imageKey(raw);
    if (key !== null && known.has(key) && !found.includes(key)) found.push(key);
  }
  return found;
}

export function uploadName(fileName: string, taken: ReadonlySet<string>): string {
  const cleaned = fileName.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^[.-]+/, "").slice(0, 100) || "image";
  const dot = cleaned.lastIndexOf(".");
  const [stem, extension] = dot > 0 ? [cleaned.slice(0, dot), cleaned.slice(dot)] : [cleaned, ""];
  let name = `images/${cleaned}`;
  for (let number = 2; taken.has(name); number += 1) name = `images/${stem}-${number}${extension}`;
  return name;
}

export function slugOf(title: string): string {
  return title
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 100)
    .replace(/-+$/, "");
}

export function imageMarkdown(name: string, alt: string): string {
  return `![${alt.replace(/[[\]\n]/g, " ").trim() || name}](${name})`;
}

export type ParamSource = { get(name: string): string | null };
export type FolderCrumb = { name: string; path: string };

export function folderOf(value: string | null): string {
  return (value ?? "")
    .split("/")
    .map((part) => part.trim().replace(/\s+/g, " "))
    .filter(Boolean)
    .join("/");
}

export function parseDocsView(source: ParamSource) {
  return {
    folder: folderOf(source.get("folder")),
    q: (source.get("q") ?? "").trim(),
    archived: source.get("archived") === "1",
    cursor: source.get("cursor") ?? "",
  };
}

export function docsViewSearch(view: { folder: string; q: string; archived: boolean; cursor: string }): Record<string, string> {
  return { folder: view.folder, q: view.q, archived: view.archived ? "1" : "", cursor: view.cursor };
}

export function folderCrumbs(folder: string): FolderCrumb[] {
  const parts = folder ? folder.split("/") : [];
  return parts.map((name, index) => ({ name, path: parts.slice(0, index + 1).join("/") }));
}
