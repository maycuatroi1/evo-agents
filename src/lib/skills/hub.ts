import { createHash } from "node:crypto";
import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { packBundle } from "./archive";
import { fileBytes, isEvalFile, type SkillFile } from "./format";

// A reviewed skill published as a version of a project skill on the hub, so the crew's hub agents whose skill axis
// allows its name see it (skills_prompt) and read its files (skill_read). Four calls, as a writer of the project:
// POST /v1/blobs/uploads for the bundle's blob, the presigned PUT of its bytes (skipped when the hub has it), POST
// /v1/blobs/commit, then POST /v1/skills/projects/{project}/{name}/versions. The same files give the same bundle, so
// a version published again is the hub's same blob.

export interface Published {
  version: number;
  sha256: string;
  size: number;
}

export type PutBlob = (url: string, body: Buffer) => Promise<Response>;

const json = { "Content-Type": "application/json" };

const defaultPut: PutBlob = (url, body) =>
  fetch(url, { method: "PUT", headers: { "Content-Type": "application/octet-stream", "Content-Length": String(body.length) }, body: new Uint8Array(body) });

/** The bundle of a skill's files without its evals: a hub agent never reads what its answers are graded against. */
export function bundleOf(files: SkillFile[]): { bundle: Buffer; sha256: string } {
  const bundle = packBundle(files.filter((f) => !isEvalFile(f.path)).map((f) => ({ path: f.path, data: fileBytes(f) })));
  return { bundle, sha256: createHash("sha256").update(bundle).digest("hex") };
}

async function refused(res: Response, what: string): Promise<HubError> {
  const detail = await res
    .json()
    .then((b: { detail?: unknown }) => (typeof b?.detail === "string" ? `: ${b.detail}` : ""))
    .catch(() => "");
  return new HubError(res.status, `the hub refused ${what} (${res.status})${detail}`);
}

export async function publishSkill(
  hub: HubCall,
  project: string,
  name: string,
  files: SkillFile[],
  source: { repo: string | null; commit: string | null } = { repo: null, commit: null },
  put: PutBlob = defaultPut,
): Promise<Published> {
  const { bundle, sha256 } = bundleOf(files);
  const size = bundle.length;
  const asked = await hub("/v1/blobs/uploads", { method: "POST", headers: json, body: JSON.stringify({ project, items: [{ sha256, size, kind: "skill-bundle" }] }) });
  if (!asked.ok) throw await refused(asked, "the skill's upload");
  const { uploads = [] } = (await asked.json()) as { uploads?: { sha256: string; upload_id: string; url: string }[] };
  const upload = uploads.find((u) => u.sha256 === sha256);
  if (upload) {
    const sent = await put(upload.url, bundle);
    if (!sent.ok) throw new HubError(502, `the blob store refused the skill's bytes (${sent.status})`);
    const committed = await hub("/v1/blobs/commit", { method: "POST", headers: json, body: JSON.stringify({ project, upload_ids: [upload.upload_id] }) });
    if (!committed.ok) throw await refused(committed, "the skill's blob");
  }
  // The hub takes a source as both a repository and a commit of 7 to 64 hex characters, or neither.
  const pinned = source.repo && source.commit && /^[0-9a-f]{7,64}$/.test(source.commit) ? { source_repo: source.repo, source_commit: source.commit } : {};
  const res = await hub(`/v1/skills/projects/${encodeURIComponent(project)}/${encodeURIComponent(name)}/versions`, {
    method: "POST",
    headers: json,
    body: JSON.stringify({ sha256, size, ...pinned }),
  });
  if (!res.ok) throw await refused(res, `the version of the skill ${name}`);
  const body = (await res.json()) as { latest?: { version?: number } };
  return { version: body.latest?.version ?? 0, sha256, size };
}
