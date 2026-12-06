import { browserApi } from "@/lib/api/browser";
import { call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { ApiError, fromResponse, networkError } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type KgUpload = Schemas["KgUpload"];
export type KgUploadStarted = Schemas["KgUploadStarted"];

export const ARCHIVE_SUFFIXES = [".zip", ".tar", ".tar.gz", ".tgz"] as const;
export const ARCHIVE_ACCEPT = ".zip,.tar,.tar.gz,.tgz,application/zip,application/x-tar,application/gzip";
export const PARALLEL_PARTS = 3;
export const PART_TRIES = 3;

export function isArchive(name: string): boolean {
  const lower = name.toLowerCase();
  return ARCHIVE_SUFFIXES.some((suffix) => lower.endsWith(suffix));
}

export function defaultSource(name: string): string {
  let stem = name;
  for (const suffix of [".tar.gz", ".tgz", ".zip", ".tar"]) {
    if (stem.toLowerCase().endsWith(suffix)) {
      stem = stem.slice(0, -suffix.length);
      break;
    }
  }
  const cleaned = stem
    .replace(/[^A-Za-z0-9._-]+/g, "-")
    .replace(/^[-.]+|[-.]+$/g, "")
    .slice(0, 200);
  return cleaned || "archive";
}

export type StartAsk = {
  project: string;
  name: string;
  size: number;
  sha256: string;
  source?: string | null;
  label?: string | null;
  newProject?: boolean;
};

export async function startUpload(ask: StartAsk, headers: Record<string, string>): Promise<KgUploadStarted> {
  return call(
    browserApi().POST("/v1/kg/{project}/uploads", {
      params: { path: { project: ask.project } },
      headers,
      body: {
        name: ask.name,
        size: ask.size,
        sha256: ask.sha256,
        source: ask.source || null,
        label: ask.label || null,
        new_project: Boolean(ask.newProject),
      },
    }),
  );
}

export async function completeUpload(project: string, id: number, headers: Record<string, string>): Promise<KgUpload> {
  return call(
    browserApi().POST("/v1/kg/{project}/uploads/{upload_id}/complete", {
      params: { path: { project, upload_id: id } },
      headers,
    }),
  );
}

export function sendPart(
  url: string,
  body: Blob,
  headers: Record<string, string>,
  onProgress: (sent: number) => void,
  signal: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException("The upload was cancelled.", "AbortError"));
    const request = new XMLHttpRequest();
    request.open("PUT", url);
    request.setRequestHeader("content-type", "application/octet-stream");
    request.setRequestHeader("accept", "application/json");
    for (const [name, value] of Object.entries(headers)) request.setRequestHeader(name, value);
    request.upload.onprogress = (event) => onProgress(event.loaded);
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) return resolve();
      let parsed: unknown = null;
      try {
        parsed = request.responseText ? JSON.parse(request.responseText) : null;
      } catch {
        parsed = null;
      }
      const response = new Response(null, {
        status: request.status,
        headers: { "x-request-id": request.getResponseHeader("x-request-id") ?? "" },
      });
      reject(fromResponse(response, parsed));
    };
    request.onerror = () => reject(networkError(new Error("The part did not reach the hub.")));
    request.onabort = () => reject(new DOMException("The upload was cancelled.", "AbortError"));
    signal.addEventListener("abort", () => request.abort(), { once: true });
    request.send(body);
  });
}

export function partUrl(project: string, id: number, number: number): string {
  return `/v1/kg/${encodeURIComponent(project)}/uploads/${id}/parts/${number}`;
}

export function partRanges(size: number, partSize: number): Map<number, [number, number]> {
  const ranges = new Map<number, [number, number]>();
  for (let start = 0, number = 1; start < size; start += partSize, number++) {
    ranges.set(number, [start, Math.min(start + partSize, size)]);
  }
  return ranges;
}

function retryable(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  return error.status === 0 || error.status === 429 || error.status >= 500;
}

export type PartsProgress = (number: number, sent: number) => void;

export async function sendMissingParts(
  project: string,
  file: Blob,
  started: KgUploadStarted,
  headers: Record<string, string>,
  onPart: PartsProgress,
  signal: AbortSignal,
  wait: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
): Promise<void> {
  const ranges = partRanges(started.size, started.part_size);
  const held = new Set(started.done);
  const queue = [...ranges.keys()].filter((number) => !held.has(number));
  const worker = async () => {
    for (let number = queue.shift(); number !== undefined; number = queue.shift()) {
      const [start, end] = ranges.get(number)!;
      for (let attempt = 1; ; attempt++) {
        try {
          await sendPart(
            partUrl(project, started.id, number),
            file.slice(start, end),
            headers,
            (sent) => onPart(number, Math.min(sent, end - start)),
            signal,
          );
          onPart(number, end - start);
          break;
        } catch (error) {
          onPart(number, 0);
          if (attempt >= PART_TRIES || !retryable(error) || signal.aborted) throw error;
          await wait(1000 * 2 ** (attempt - 1));
        }
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(PARALLEL_PARTS, queue.length) }, worker));
}

export function uploadHeaders(): Promise<Record<string, string>> {
  return csrfHeaders(browserApi());
}
