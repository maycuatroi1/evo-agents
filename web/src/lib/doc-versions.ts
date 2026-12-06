import { queryOptions } from "@tanstack/react-query";

import { call } from "./api/client";
import type { components } from "./api/schema";
import type { ChatAuthor } from "./chats";
import { baseName, textKind, type ViewedFile } from "./outputs";
import type { ApiSource } from "./queries";

export type HubDocVersion = components["schemas"]["DocVersion"];

export type DocVersion = { key: string; file: ViewedFile; author: ChatAuthor | null; at: string; seq: number | null };

export const MAX_DOC_BYTES = 2 * 1024 * 1024;

export function isDoc(file: Pick<ViewedFile, "name" | "media_type" | "viewer">): boolean {
  if (file.viewer === "text") return true;
  return file.viewer === "none" && textKind(file) !== "plain";
}

export function docKey(name: string): string {
  return baseName(name.trim()).toLowerCase();
}

export function versionKey(file: Pick<ViewedFile, "source" | "id">): string {
  return `${file.source === "attached" ? "attachment" : "output"}-${file.id}`;
}

export function hubVersion(version: HubDocVersion): DocVersion {
  const file: ViewedFile = {
    id: version.id,
    source: version.source,
    name: version.name,
    media_type: version.media_type,
    viewer: version.viewer,
    size: version.size,
    sha256: version.sha256,
    caption: version.caption,
    created_at: version.created_at,
    url: version.url,
  };
  return { key: versionKey(file), file, author: version.author, at: version.created_at, seq: version.seq };
}

function order(a: DocVersion, b: DocVersion): number {
  if (a.seq !== null && b.seq !== null) return a.seq - b.seq;
  return Date.parse(a.at) - Date.parse(b.at);
}

export function mergeVersions(...lists: readonly (readonly DocVersion[])[]): DocVersion[] {
  const byKey = new Map<string, DocVersion>();
  for (const list of lists) for (const version of list) if (!byKey.has(version.key) && isDoc(version.file)) byKey.set(version.key, version);
  return [...byKey.values()].sort(order);
}

export const docVersionKeys = {
  chat: (chatId: number, name: string) => ["doc-versions", "chat", chatId, docKey(name)] as const,
  run: (project: string, runId: number, name: string) => ["doc-versions", "run", project, runId, docKey(name)] as const,
};

export const chatDocVersionsQuery = (api: ApiSource, chatId: number, name: string) =>
  queryOptions({
    queryKey: docVersionKeys.chat(chatId, name),
    queryFn: async ({ signal }) => {
      const answer = await call(api().GET("/v1/chats/{chat_id}/doc-versions", { params: { path: { chat_id: chatId }, query: { name } }, signal }));
      return answer.versions.map(hubVersion);
    },
    retry: 1,
  });

export const runDocVersionsQuery = (api: ApiSource, project: string, runId: number, name: string, refetchInterval: number | false = false) =>
  queryOptions({
    queryKey: docVersionKeys.run(project, runId, name),
    queryFn: async ({ signal }) => {
      const answer = await call(
        api().GET("/v1/projects/{project}/runs/{run_id}/doc-versions", { params: { path: { project, run_id: runId }, query: { name } }, signal }),
      );
      return answer.versions.map(hubVersion);
    },
    refetchInterval,
    retry: 1,
  });
