import { beforeEach, describe, expect, it, vi } from "vitest";

// Signed out, a route answers 401 before it reads anything: no id of an asset, upload or campaign is probeable.
const reads = vi.hoisted(() => ({ count: 0 }));
vi.mock("@/lib/session", () => ({ currentSession: async () => null }));
vi.mock("@/db/client", () => ({
  db: () => {
    reads.count += 1;
    throw new Error("the database was read before the session check");
  },
}));

const id = "00000000-0000-4000-8000-000000000000";
const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
const post = () => new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: "{}" });
const get = () => new Request("https://app.test/x", { headers: { host: "app.test" } });

describe("routes check the session first", () => {
  beforeEach(() => {
    reads.count = 0;
  });

  it.each([
    ["dam/uploads/[id]/parts", () => import("@/app/api/dam/uploads/[id]/parts/route").then((m) => m.POST(post(), ctx({ id })))],
    ["dam/uploads/[id]/complete", () => import("@/app/api/dam/uploads/[id]/complete/route").then((m) => m.POST(post(), ctx({ id })))],
    ["dam/uploads/[id]/abort", () => import("@/app/api/dam/uploads/[id]/abort/route").then((m) => m.POST(post(), ctx({ id })))],
    ["dam/assets/[id]/url", () => import("@/app/api/dam/assets/[id]/url/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]", () => import("@/app/api/campaigns/[id]/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/steps/[step]", () => import("@/app/api/campaigns/[id]/steps/[step]/route").then((m) => m.PUT(post(), ctx({ id, step: "execute" })))],
    ["campaigns/[id]/dispatch", () => import("@/app/api/campaigns/[id]/dispatch/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/versions", () => import("@/app/api/campaigns/[id]/versions/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/versions/undo", () => import("@/app/api/campaigns/[id]/versions/undo/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/direction", () => import("@/app/api/campaigns/[id]/direction/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/review GET", () => import("@/app/api/campaigns/[id]/review/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/review POST", () => import("@/app/api/campaigns/[id]/review/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/review/dlp POST", () => import("@/app/api/campaigns/[id]/review/dlp/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/review/config GET", () => import("@/app/api/campaigns/[id]/review/config/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/review/config PUT", () => import("@/app/api/campaigns/[id]/review/config/route").then((m) => m.PUT(post(), ctx({ id })))],
    ["campaigns/[id]/review/judge POST", () => import("@/app/api/campaigns/[id]/review/judge/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/review/judge/confirm POST", () => import("@/app/api/campaigns/[id]/review/judge/confirm/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/thread", () => import("@/app/api/campaigns/[id]/thread/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/thread/stream", () => import("@/app/api/campaigns/[id]/thread/stream/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/thread/runs", () => import("@/app/api/campaigns/[id]/thread/runs/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/thread/crew", () => import("@/app/api/campaigns/[id]/thread/crew/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/video GET", () => import("@/app/api/campaigns/[id]/video/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/video PATCH", () => import("@/app/api/campaigns/[id]/video/route").then((m) => m.PATCH(post(), ctx({ id })))],
    ["campaigns/[id]/video/chat", () => import("@/app/api/campaigns/[id]/video/chat/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/video/pins", () => import("@/app/api/campaigns/[id]/video/pins/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/video/renders", () => import("@/app/api/campaigns/[id]/video/renders/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/flow GET", () => import("@/app/api/campaigns/[id]/flow/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/flow PATCH", () => import("@/app/api/campaigns/[id]/flow/route").then((m) => m.PATCH(post(), ctx({ id })))],
    ["campaigns/[id]/flow/run", () => import("@/app/api/campaigns/[id]/flow/run/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/flow/chat", () => import("@/app/api/campaigns/[id]/flow/chat/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/flow/proposals/[pid]", () => import("@/app/api/campaigns/[id]/flow/proposals/[pid]/route").then((m) => m.POST(post(), ctx({ id, pid: id })))],
    ["campaigns/[id]/thread/messages", () => import("@/app/api/campaigns/[id]/thread/messages/route").then((m) => m.POST(post(), ctx({ id })))],
    ["spaces/[slug]/brain", () => import("@/app/api/spaces/[slug]/brain/route").then((m) => m.PUT(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/brain/check", () => import("@/app/api/spaces/[slug]/brain/check/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/brain/sync", () => import("@/app/api/spaces/[slug]/brain/sync/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/prompts", () => import("@/app/api/spaces/[slug]/prompts/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/prompts/[prompt]", () => import("@/app/api/spaces/[slug]/prompts/[prompt]/route").then((m) => m.GET(get(), ctx({ slug: "lumen", prompt: "kv-concept" })))],
    ["prompts/[id]/use", () => import("@/app/api/prompts/[id]/use/route").then((m) => m.POST(post(), ctx({ id })))],
    ["spaces/[slug]/curator", () => import("@/app/api/spaces/[slug]/curator/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["curator/[id]", () => import("@/app/api/curator/[id]/route").then((m) => m.POST(post(), ctx({ id })))],
    ["spaces/[slug]/dashboard", () => import("@/app/api/spaces/[slug]/dashboard/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/assets", () => import("@/app/api/spaces/[slug]/assets/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["dam/assets/[id]/text", () => import("@/app/api/dam/assets/[id]/text/route").then((m) => m.GET(get(), ctx({ id })))],
    ["spaces/[slug]/knowledge GET", () => import("@/app/api/spaces/[slug]/knowledge/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/knowledge POST", () => import("@/app/api/spaces/[slug]/knowledge/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/knowledge PATCH", () => import("@/app/api/spaces/[slug]/knowledge/route").then((m) => m.PATCH(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/knowledge/review", () => import("@/app/api/spaces/[slug]/knowledge/review/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/policy GET", () => import("@/app/api/spaces/[slug]/policy/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/policy PUT", () => import("@/app/api/spaces/[slug]/policy/route").then((m) => m.PUT(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/review-config GET", () => import("@/app/api/spaces/[slug]/review-config/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/review-config PUT", () => import("@/app/api/spaces/[slug]/review-config/route").then((m) => m.PUT(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/assets/catalog GET", () => import("@/app/api/spaces/[slug]/assets/catalog/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/assets/catalog/export GET", () => import("@/app/api/spaces/[slug]/assets/catalog/export/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/assets/[id] GET", () => import("@/app/api/spaces/[slug]/assets/[id]/route").then((m) => m.GET(get(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/assets/[id] PATCH", () => import("@/app/api/spaces/[slug]/assets/[id]/route").then((m) => m.PATCH(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/assets/bulk POST", () => import("@/app/api/spaces/[slug]/assets/bulk/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/assets/collections POST", () => import("@/app/api/spaces/[slug]/assets/collections/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/assets/collections/[id] DELETE", () => import("@/app/api/spaces/[slug]/assets/collections/[id]/route").then((m) => m.DELETE(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive GET", () => import("@/app/api/spaces/[slug]/drive/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/drive/folders POST", () => import("@/app/api/spaces/[slug]/drive/folders/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/drive/folders/[id] GET", () => import("@/app/api/spaces/[slug]/drive/folders/[id]/route").then((m) => m.GET(get(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive/files POST", () => import("@/app/api/spaces/[slug]/drive/files/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/drive/files/[id] GET", () => import("@/app/api/spaces/[slug]/drive/files/[id]/route").then((m) => m.GET(get(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive/files/[id]/versions POST", () => import("@/app/api/spaces/[slug]/drive/files/[id]/versions/route").then((m) => m.POST(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive/files/[id]/restore POST", () => import("@/app/api/spaces/[slug]/drive/files/[id]/restore/route").then((m) => m.POST(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive/imports POST", () => import("@/app/api/spaces/[slug]/drive/imports/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/drive/imports/[id] DELETE", () => import("@/app/api/spaces/[slug]/drive/imports/[id]/route").then((m) => m.DELETE(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive/imports/[id]/credential PUT", () => import("@/app/api/spaces/[slug]/drive/imports/[id]/credential/route").then((m) => m.PUT(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/drive/imports/[id]/sync POST", () => import("@/app/api/spaces/[slug]/drive/imports/[id]/sync/route").then((m) => m.POST(post(), ctx({ slug: "lumen", id })))],
    ["spaces/[slug]/events", () => import("@/app/api/spaces/[slug]/events/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["versions/[id]/pins", () => import("@/app/api/versions/[id]/pins/route").then((m) => m.POST(post(), ctx({ id })))],
    ["connectors", () => import("@/app/api/connectors/route").then((m) => m.GET(get()))],
    ["connectors/[id] PATCH", () => import("@/app/api/connectors/[id]/route").then((m) => m.PATCH(post(), ctx({ id: "runway" })))],
    ["connectors/[id]/key PUT", () => import("@/app/api/connectors/[id]/key/route").then((m) => m.PUT(post(), ctx({ id: "runway" })))],
    ["connectors/[id]/key DELETE", () => import("@/app/api/connectors/[id]/key/route").then((m) => m.DELETE(post(), ctx({ id: "runway" })))],
    ["connectors/[id]/spaces", () => import("@/app/api/connectors/[id]/spaces/route").then((m) => m.PUT(post(), ctx({ id: "runway" })))],
    ["connectors/[id]/test", () => import("@/app/api/connectors/[id]/test/route").then((m) => m.POST(post(), ctx({ id: "runway" })))],
    ["connectors/routing", () => import("@/app/api/connectors/routing/route").then((m) => m.PUT(post()))],
    ["connectors/routing/apply", () => import("@/app/api/connectors/routing/apply/route").then((m) => m.POST(post()))],
    ["connectors/jobs/[id]", () => import("@/app/api/connectors/jobs/[id]/route").then((m) => m.GET(get(), ctx({ id })))],
    ["spaces/[slug]/generate", () => import("@/app/api/spaces/[slug]/generate/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["access/users GET", () => import("@/app/api/access/users/route").then((m) => m.GET(get()))],
    ["access/users POST", () => import("@/app/api/access/users/route").then((m) => m.POST(post()))],
    ["access/users/[login] PATCH", () => import("@/app/api/access/users/[login]/route").then((m) => m.PATCH(post(), ctx({ login: "lumen" })))],
    ["access/users/[login]/deactivate", () => import("@/app/api/access/users/[login]/deactivate/route").then((m) => m.POST(post(), ctx({ login: "lumen" })))],
    ["access/users/[login]/reactivate", () => import("@/app/api/access/users/[login]/reactivate/route").then((m) => m.POST(post(), ctx({ login: "lumen" })))],
    ["access/profiles GET", () => import("@/app/api/access/profiles/route").then((m) => m.GET(get()))],
    ["access/profiles PUT", () => import("@/app/api/access/profiles/route").then((m) => m.PUT(post()))],
    ["access/spaces GET", () => import("@/app/api/access/spaces/route").then((m) => m.GET(get()))],
    ["access/spaces/[slug]/hub-project PUT", () => import("@/app/api/access/spaces/[slug]/hub-project/route").then((m) => m.PUT(post(), ctx({ slug: "lumen" })))],
    ["access/spaces/[slug]/crew-sync POST", () => import("@/app/api/access/spaces/[slug]/crew-sync/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["access/groups GET", () => import("@/app/api/access/groups/route").then((m) => m.GET(get()))],
    ["access/groups POST", () => import("@/app/api/access/groups/route").then((m) => m.POST(post()))],
    ["access/groups/[id] DELETE", () => import("@/app/api/access/groups/[id]/route").then((m) => m.DELETE(post(), ctx({ id })))],
    ["access/sync", () => import("@/app/api/access/sync/route").then((m) => m.POST(post()))],
    ["access/audit", () => import("@/app/api/access/audit/route").then((m) => m.GET(get()))],
    ["budgets GET", () => import("@/app/api/budgets/route").then((m) => m.GET(get()))],
    ["budgets PUT", () => import("@/app/api/budgets/route").then((m) => m.PUT(post()))],
    ["budgets DELETE", () => import("@/app/api/budgets/route").then((m) => m.DELETE(post()))],
    ["budgets/ledger", () => import("@/app/api/budgets/ledger/route").then((m) => m.GET(get()))],
    ["budgets/overruns", () => import("@/app/api/budgets/overruns/route").then((m) => m.POST(post()))],
    ["budgets/overruns/[id]", () => import("@/app/api/budgets/overruns/[id]/route").then((m) => m.POST(post(), ctx({ id })))],
    ["spaces/[slug]/skills GET", () => import("@/app/api/spaces/[slug]/skills/route").then((m) => m.GET(get(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/skills POST", () => import("@/app/api/spaces/[slug]/skills/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["spaces/[slug]/skills/drafts POST", () => import("@/app/api/spaces/[slug]/skills/drafts/route").then((m) => m.POST(post(), ctx({ slug: "lumen" })))],
    ["skills/[id] GET", () => import("@/app/api/skills/[id]/route").then((m) => m.GET(get(), ctx({ id })))],
    ["skills/[id] POST", () => import("@/app/api/skills/[id]/route").then((m) => m.POST(post(), ctx({ id })))],
    ["skill-sources/[id] POST", () => import("@/app/api/skill-sources/[id]/route").then((m) => m.POST(post(), ctx({ id })))],
  ])("%s answers 401 without reading the database", async (_name, call) => {
    const res = await call();
    expect(res.status).toBe(401);
    expect(reads.count).toBe(0);
  });
});
