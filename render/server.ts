// The render service: a small HTTP server next to a static ffmpeg, inside the VPC network only. The app posts a
// render spec (presigned addresses in, a presigned PUT out); the service queues it, runs at most RENDER_CONCURRENCY
// ffmpeg at once, puts the MP4 straight back in the bucket and tells the app on a signed callback. It never sees a
// bucket key, a database or the hub. Run with `node render/server.ts` (Node strips the types).

import { spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { mkdir, rm, stat, writeFile } from "node:fs/promises";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { Readable } from "node:stream";
import { timingSafeEqual } from "node:crypto";
import { pathToFileURL } from "node:url";
import { RenderQueue, SpecError, ffmpegArgs, parseProgress, validateSpec, type JobView, type RenderSpec } from "../src/lib/render/engine.ts";
import { sign } from "../src/lib/hmac.ts";

export interface ServiceEnv {
  token: string;
  concurrency: number;
  maxQueued: number;
  callbackUrl: string | null;
  font: string;
  workdir: string;
  ffmpeg: string;
  timeoutMs: number;
  /** The hosts media may be read from and written to; empty allows any. */
  mediaHosts: string[];
}

export function serviceEnv(env: Record<string, string | undefined> = process.env): ServiceEnv {
  const token = env.RENDER_TOKEN ?? "";
  if (token.length < 16) throw new Error("RENDER_TOKEN is required, 16 characters or more");
  return {
    token,
    concurrency: Number(env.RENDER_CONCURRENCY ?? 1),
    maxQueued: Number(env.RENDER_MAX_QUEUED ?? 4),
    callbackUrl: env.RENDER_CALLBACK_URL || null,
    font: env.RENDER_FONT ?? "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    workdir: env.RENDER_WORKDIR ?? "/work",
    ffmpeg: env.FFMPEG ?? "/usr/local/bin/ffmpeg",
    timeoutMs: Number(env.RENDER_TIMEOUT_MS ?? 15 * 60_000),
    mediaHosts: (env.RENDER_MEDIA_HOSTS ?? "")
      .split(",")
      .map((h) => h.trim().toLowerCase())
      .filter(Boolean),
  };
}

/** An error text without the query strings of the addresses it names: a presigned signature never reaches a log. */
export function scrub(text: string): string {
  return text.replace(/(https?:\/\/[^\s?'"]+)\?[^\s'"]*/g, "$1?...").slice(-500);
}

/** Cut one spec with ffmpeg, then PUT the MP4 on its presigned address; the work directory goes either way. */
export function ffmpegRunner(e: ServiceEnv, fetchImpl: typeof fetch = fetch) {
  return async (spec: RenderSpec, progress: (pct: number) => void): Promise<{ bytes: number }> => {
    const dir = `${e.workdir}/${spec.id}`;
    await mkdir(dir, { recursive: true });
    try {
      const plan = ffmpegArgs(spec, dir, e.font);
      for (const f of plan.files) await writeFile(f.path, f.content, "utf8");
      await new Promise<void>((resolve, reject) => {
        const child = spawn(e.ffmpeg, plan.args, { stdio: ["ignore", "pipe", "pipe"] });
        let err = "";
        const timer = setTimeout(() => child.kill("SIGKILL"), e.timeoutMs);
        child.stdout.setEncoding("utf8").on("data", (c: string) => {
          const p = parseProgress(c, plan.durationMs);
          if (p !== null) progress(p);
        });
        child.stderr.setEncoding("utf8").on("data", (c: string) => {
          err = (err + c).slice(-4000);
        });
        child.on("error", (x) => {
          clearTimeout(timer);
          reject(new Error(`ffmpeg did not start: ${x.message}`));
        });
        child.on("close", (code, signal) => {
          clearTimeout(timer);
          if (code === 0) resolve();
          else reject(new Error(signal ? `ffmpeg stopped (${signal}), over ${e.timeoutMs / 1000} s or out of memory` : `ffmpeg failed: ${scrub(err.trim()) || `exit ${code}`}`));
        });
      });
      const { size } = await stat(plan.output);
      const res = await fetchImpl(spec.output.url, {
        method: "PUT",
        headers: { "Content-Type": "video/mp4", "Content-Length": String(size) },
        body: Readable.toWeb(createReadStream(plan.output)) as unknown as BodyInit,
        duplex: "half",
      } as RequestInit);
      if (!res.ok) throw new Error(`the bucket refused the upload (${res.status})`);
      return { bytes: size };
    } finally {
      await rm(dir, { recursive: true, force: true }).catch(() => undefined);
    }
  };
}

/** Tell the app of a job's change, signed with the shared token. A finished job is retried a few times; progress is
 * best effort. */
export function callbackSender(e: ServiceEnv, fetchImpl: typeof fetch = fetch, wait = (ms: number) => new Promise((r) => setTimeout(r, ms))) {
  let lastSent = new Map<string, number>();
  return async (job: JobView): Promise<void> => {
    if (!e.callbackUrl) return;
    const final = job.status === "done" || job.status === "failed";
    if (job.status === "running" && (lastSent.get(job.id) ?? -10) + 10 > job.progress && job.progress !== 0) return;
    lastSent.set(job.id, job.progress);
    if (final) lastSent.delete(job.id);
    if (lastSent.size > 1000) lastSent = new Map();
    const body = JSON.stringify(job);
    for (let attempt = 0; attempt < (final ? 5 : 1); attempt++) {
      const ts = String(Math.floor(Date.now() / 1000));
      try {
        const res = await fetchImpl(e.callbackUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json", "x-render-timestamp": ts, "x-render-signature": sign(e.token, ts, body) },
          body,
        });
        if (res.ok || (res.status >= 400 && res.status < 500)) return;
      } catch {
        // the app is restarting: try again
      }
      if (final) await wait(1000 * 2 ** attempt);
    }
  };
}

function authorized(e: ServiceEnv, header: string | undefined): boolean {
  const given = Buffer.from(header ?? "");
  const expected = Buffer.from(`Bearer ${e.token}`);
  return given.length === expected.length && timingSafeEqual(given, expected);
}

async function readBody(req: IncomingMessage, limit: number): Promise<string> {
  let size = 0;
  const chunks: Buffer[] = [];
  for await (const c of req) {
    size += (c as Buffer).length;
    if (size > limit) throw new SpecError("the spec is too large");
    chunks.push(c as Buffer);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function send(res: ServerResponse, status: number, body: unknown) {
  res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  res.end(JSON.stringify(body));
}

/** The service's routes over a queue: GET /health, POST /jobs, GET /jobs/:id. */
export function renderHandler(e: ServiceEnv, queue: RenderQueue) {
  const allowHost = (host: string) => !e.mediaHosts.length || e.mediaHosts.includes(host.toLowerCase());
  return async (req: IncomingMessage, res: ServerResponse) => {
    try {
      const url = new URL(req.url ?? "/", "http://render");
      if (req.method === "GET" && url.pathname === "/health") return send(res, 200, { ok: true, ...queue.stats() });
      if (!authorized(e, req.headers.authorization)) return send(res, 401, { error: "unauthorized" });
      if (req.method === "POST" && url.pathname === "/jobs") {
        let spec: RenderSpec;
        try {
          spec = validateSpec(JSON.parse(await readBody(req, 1_000_000)), allowHost);
        } catch (x) {
          return send(res, 400, { error: x instanceof SpecError ? x.message : "the spec is not JSON" });
        }
        const out = queue.submit(spec);
        if (!out.accepted) return send(res, 429, { error: "the render queue is full, try again later", ...queue.stats() });
        return send(res, out.duplicate ? 200 : 202, { job: out.job, ...queue.stats() });
      }
      const m = /^\/jobs\/([A-Za-z0-9-]{1,80})$/.exec(url.pathname);
      if (req.method === "GET" && m) {
        const job = queue.status(m[1]!);
        return job ? send(res, 200, { job }) : send(res, 404, { error: "no such job" });
      }
      return send(res, 404, { error: "not found" });
    } catch {
      if (!res.headersSent) return send(res, 500, { error: "render service error" });
    }
  };
}

function main() {
  const e = serviceEnv();
  const callback = callbackSender(e);
  const queue = new RenderQueue({
    concurrency: e.concurrency,
    maxQueued: e.maxQueued,
    run: ffmpegRunner(e),
    onChange: (job) => void callback(job),
  });
  const port = Number(process.env.PORT ?? 8080);
  const server = createServer(renderHandler(e, queue));
  server.listen(port, "0.0.0.0", () => console.log(`render: listening on ${port}, ${queue.concurrency} at once`));
  const stop = () => {
    server.close();
    void queue.idle().then(() => process.exit(0));
    setTimeout(() => process.exit(0), 30_000).unref();
  };
  process.on("SIGTERM", stop);
  process.on("SIGINT", stop);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
