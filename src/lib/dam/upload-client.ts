// The browser side of a multipart upload to the asset store: start it, sign the parts in batches, PUT each slice of
// the file to its URL and keep the ETag the store answers, then complete it. Any failure aborts the upload, so no
// half-written object stays behind. `fetch` is passed in, so the tests run it without a network.

export interface UploadPlan {
  assetId: string;
  partSize: number;
  partCount: number;
}

export interface UploadFile {
  name: string;
  type: string;
  size: number;
  slice(start: number, end: number): Blob;
}

type Fetch = typeof fetch;

/** The parts signed in one request, as the parts route allows. */
export const SIGN_BATCH = 200;

async function json<T>(f: Fetch, path: string, body: unknown): Promise<T> {
  const res = await f(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok) throw new Error(typeof out.error === "string" ? out.error : `error ${res.status}`);
  return out as T;
}

/** How many times one part is sent before the upload gives up; a part that failed is sent again alone. */
export const PART_ATTEMPTS = 3;

/** The byte range of part `n` (1-based) of a file of `size` bytes cut in `partSize` slices. */
export function partRange(n: number, partSize: number, size: number): [number, number] {
  const start = (n - 1) * partSize;
  return [start, Math.min(start + partSize, size)];
}

async function sendPart(f: Fetch, part: { partNumber: number; url: string }, body: Blob, signal?: AbortSignal): Promise<string> {
  for (let attempt = 1; ; attempt++) {
    const res = await f(part.url, { method: "PUT", body, signal }).catch((e: unknown) => {
      if (signal?.aborted || attempt >= PART_ATTEMPTS) throw e;
      return null;
    });
    const etag = res?.ok ? res.headers.get("ETag") : null;
    if (etag) return etag;
    if (attempt >= PART_ATTEMPTS) throw new Error(`part ${part.partNumber} failed`);
  }
}

/** Uploads `file` to the space's asset store; `onProgress` gets the share of bytes sent, 0 to 1. Returns the asset id. */
export async function uploadAsset(space: string, file: UploadFile, opts: { fetch?: Fetch; onProgress?: (done: number) => void; signal?: AbortSignal } = {}): Promise<string> {
  const f = opts.fetch ?? fetch;
  const plan = await json<UploadPlan>(f, "/api/dam/uploads", { space, name: file.name, contentType: file.type || "application/octet-stream", size: file.size });
  const base = `/api/dam/uploads/${plan.assetId}`;
  const done: { partNumber: number; etag: string }[] = [];
  let sent = 0;
  try {
    for (let first = 1; first <= plan.partCount; first += SIGN_BATCH) {
      const numbers = Array.from({ length: Math.min(SIGN_BATCH, plan.partCount - first + 1) }, (_, i) => first + i);
      const { parts } = await json<{ parts: { partNumber: number; url: string }[] }>(f, `${base}/parts`, { partNumbers: numbers });
      for (const p of parts) {
        if (opts.signal?.aborted) throw new Error("upload cancelled");
        const [start, end] = partRange(p.partNumber, plan.partSize, file.size);
        done.push({ partNumber: p.partNumber, etag: await sendPart(f, p, file.slice(start, end), opts.signal) });
        sent += end - start;
        opts.onProgress?.(file.size ? sent / file.size : 1);
      }
    }
    await json(f, `${base}/complete`, { parts: done });
    return plan.assetId;
  } catch (e) {
    await json(f, `${base}/abort`, {}).catch(() => undefined);
    throw e;
  }
}
