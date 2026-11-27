import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { skillSources } from "@/db/schema";
import { refuseWithout } from "@/lib/access/guard";
import { memberId } from "@/lib/create/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { namesOf } from "@/lib/rules/flow";
import { ArchiveError, MAX_PACKAGE, readPackage } from "@/lib/skills/archive";
import { checkRef, checkUrl, SourceError, sources } from "@/lib/skills/git";
import { installFrom, libraryOf } from "@/lib/skills/store";

// A space's skill library. Anyone in the space reads it; a member whose permission profile allows skills installs
// from a Git URL pinned to a tag or a full commit, or from a .tar.gz or .zip package uploaded for a network with no
// way out. Every skill installed is reviewed by Compliance and its evals start on the hub; none is on until they pass.

const GitBody = z.object({
  kind: z.literal("git"),
  url: z.string().trim().min(8).max(500),
  ref: z.string().trim().min(1).max(100),
  label: z.string().trim().min(1).max(80).optional(),
});

export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const lib = await libraryOf(db(), guard.space.id);
  const names = await namesOf(db(), lib.sources.map((s) => s.createdBy));
  return NextResponse.json({
    ...lib,
    sources: lib.sources.map((s) => ({ ...s, by: names[s.createdBy] ?? null })),
    role: guard.role,
    sandbox: !guard.space.hubProject,
  });
}

export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "skill", `${guard.space.name}: install a skill`);
  if (refused) return refused;
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const actor = { memberId: me, hub: guard.space.hubProject ? hubAs(guard.session.token) : null };

  if ((req.headers.get("content-type") ?? "").startsWith("multipart/form-data")) {
    if (Number(req.headers.get("content-length") ?? 0) > MAX_PACKAGE + 65_536) return NextResponse.json({ error: `the package is over ${MAX_PACKAGE / 1048576} MiB` }, { status: 413 });
    const form = await req.formData().catch(() => null);
    const file = form?.get("package");
    if (!file || typeof file === "string") return NextResponse.json({ error: "bad request" }, { status: 400 });
    if (!/\.(tar\.gz|tgz|tar|zip)$/i.test(file.name)) return NextResponse.json({ error: "upload a .tar.gz, .tgz or .zip package" }, { status: 400 });
    if (file.size > MAX_PACKAGE) return NextResponse.json({ error: `the package is over ${MAX_PACKAGE / 1048576} MiB` }, { status: 413 });
    let raw;
    try {
      raw = readPackage(Buffer.from(await file.arrayBuffer()));
    } catch (e) {
      if (e instanceof ArchiveError) return NextResponse.json({ error: e.message }, { status: 400 });
      throw e;
    }
    const label = String(form?.get("label") ?? "").trim().slice(0, 80) || file.name.slice(0, 80);
    const [source] = await d.insert(skillSources).values({ spaceId: guard.space.id, kind: "upload", label, createdBy: me }).returning();
    const out = await installFrom(d, guard.space, source!, raw, actor);
    return NextResponse.json({ source: source!, ...out }, { status: out.installed.length ? 201 : 400 });
  }

  const parsed = GitBody.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const url = checkUrl(parsed.data.url);
  if ("error" in url) return NextResponse.json({ error: url.error }, { status: 400 });
  const badRef = checkRef(parsed.data.ref);
  if (badRef) return NextResponse.json({ error: `${parsed.data.ref}: ${badRef}` }, { status: 400 });
  let pinned;
  let raw;
  try {
    pinned = await sources.git.resolve(url.url, parsed.data.ref);
    raw = await sources.git.files(url.url, pinned);
  } catch (e) {
    if (e instanceof SourceError) return NextResponse.json({ error: e.message }, { status: 422 });
    throw e;
  }
  const label = parsed.data.label ?? url.url.split("/").pop()!.replace(/\.git$/, "");
  const [source] = await d
    .insert(skillSources)
    .values({ spaceId: guard.space.id, kind: "git", label, url: url.url, ref: pinned.ref, commit: pinned.commit, createdBy: me })
    .returning();
  const out = await installFrom(d, guard.space, source!, raw, actor);
  return NextResponse.json({ source: source!, ...out }, { status: out.installed.length ? 201 : 400 });
}
