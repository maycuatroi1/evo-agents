import { deflateRawSync } from "node:zlib";
import type { HubCall } from "@/lib/dlp";

// Shared by the skills tests: a fake hub that answers the calls of the skills flow, and the packages a source gives.

export interface HubLog {
  calls: { method: string; path: string; body: unknown }[];
  runs: Map<number, { task: string; profile: string | null; input: Record<string, unknown>; state: string; output: string | null }>;
}

/** A hub that runs every task at once: an answer is `answer(task)`, a grade passes every case unless `grade` says. */
export function fakeHub(opts: { answer?: (task: string) => string; grade?: (id: string) => boolean; refuse?: (path: string) => number | null } = {}): { hub: HubCall; log: HubLog } {
  const log: HubLog = { calls: [], runs: new Map() };
  let next = 100;
  let hubVersion = 0;
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const hub: HubCall = async (path, init) => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" ? JSON.parse(init.body) : null;
    log.calls.push({ method, path, body });
    const refused = opts.refuse?.(path);
    if (refused) return json({ detail: "refused" }, refused);
    if (path.endsWith("/dlp/inspect")) return json({ blocked: false, text: body.text, findings: [] });
    if (method === "POST" && path.endsWith("/task-runs")) {
      const id = next++;
      const task = String(body.task);
      const grading = !!body.input?.grade;
      let output: string;
      if (grading) {
        const start = task.indexOf("\n[\n") + 1;
        const items = JSON.parse(task.slice(start)) as { id: string }[];
        output = JSON.stringify({ results: items.map((i) => ({ id: i.id, pass: opts.grade ? opts.grade(i.id) : true, reason: "meets the case" })) });
      } else output = opts.answer ? opts.answer(task) : "### Option 1\nSave with Lumen.\n### Option 2\nYour savings, your terms.\n### Option 3\nA rate with its conditions shown.";
      log.runs.set(id, { task, profile: body.profile ?? null, input: body.input ?? {}, state: "done", output });
      return json({ task_id: id, state: "queued" }, 201);
    }
    const run = /\/task-runs\/(\d+)$/.exec(path);
    if (run) {
      const r = log.runs.get(Number(run[1]));
      return r ? json({ state: r.state, output: r.output }) : json({ detail: "no such run" }, 404);
    }
    if (path === "/v1/blobs/uploads") return json({ uploads: body.items.map((i: { sha256: string }) => ({ sha256: i.sha256, upload_id: `up-${i.sha256.slice(0, 8)}`, url: `https://blobs.lumenops.example/${i.sha256}` })), present: [], expires_at: "" });
    if (path === "/v1/blobs/commit") return json({ blobs: [], added: 1 });
    const ver = /^\/v1\/skills\/projects\/([^/]+)\/([^/]+)\/versions$/.exec(path);
    if (ver) {
      hubVersion += 1;
      return json({ scope: "project", project: decodeURIComponent(ver[1]!), name: decodeURIComponent(ver[2]!), created: true, latest: { version: hubVersion, sha256: body.sha256, size: body.size }, audience: [] }, 201);
    }
    if (/\/agents\/[^/]+$/.test(path) && method === "GET") return json({ detail: "no such agent" }, 404);
    if (path.endsWith("/agents") && method === "POST") return json({}, 201);
    return json({ detail: `unexpected ${method} ${path}` }, 500);
  };
  return { hub, log };
}

export const SKILL_MD = (name: string, extra = "") =>
  [
    "---",
    `name: ${name}`,
    "description: >",
    "  Writes launch copy for a retail bank product.",
    "  Use it when the brief asks for a launch.",
    "metadata:",
    "  version: 2.13.5",
    "  category: content",
    "---",
    "",
    `# ${name}`,
    "",
    "Write the headline first, then the body.",
    extra,
    "",
  ].join("\n");

export const EVALS_JSON = JSON.stringify({ skill_name: "launch-copy", evals: [{ id: 1, prompt: "Write a launch headline for a card.", expected_output: "A headline.", expectations: ["Is under 12 words."] }] });

/** A zip of `files`, deflated, with Unix modes. */
export function zipOf(files: { path: string; data: Buffer; mode?: number }[]): Buffer {
  const locals: Buffer[] = [];
  const centrals: Buffer[] = [];
  let offset = 0;
  for (const f of files) {
    const name = Buffer.from(f.path);
    const data = deflateRawSync(f.data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(f.data.length, 22);
    local.writeUInt16LE(name.length, 26);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE((3 << 8) | 20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(8, 10);
    central.writeUInt32LE(data.length, 20);
    central.writeUInt32LE(f.data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(((f.mode ?? 0o100644) << 16) >>> 0, 38);
    central.writeUInt32LE(offset, 42);
    locals.push(local, name, data);
    centrals.push(central, name);
    offset += 30 + name.length + data.length;
  }
  const dir = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(files.length, 8);
  end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(dir.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, dir, end]);
}
