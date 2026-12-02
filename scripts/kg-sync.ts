import path from "node:path";
import { hubFetch } from "../src/lib/hub";
import { opsLogin, type Ops } from "../src/lib/kg/audience";
import { graphSpace, prepareSpaceChat, syncSpaceGraph } from "../src/lib/kg/store";
import { loadPreset } from "../src/lib/presets/loader";
import { closeAll, forEachOrg, ORG_USAGE, orgScope } from "./org-scope";

// pnpm kg:sync <preset> [--dry-run] [--org <slug> | --all-orgs]: for each organization (the only one without either
// flag) and each brand space of the preset, make its audience chat on the hub (the
// first time) and keep its people equal to the space's members, then write the space's typed documents to the
// enterprise's hub project. CONTROL_DATABASE_URL names the control plane, where each organization's database is found, HUB_URL the hub, and EVO_HUB_TOKEN a token
// of an admin of the project (the workspace's ops identity, the one the app uses too), read from the environment and
// never printed. The chats it makes are its own, so it is the one that can remove a person who left a space; a chat
// a person made is replaced by one of its own. Someone the hub would not take out is printed as "access not revoked"
// and makes the run fail.
const scope = orgScope(process.argv.slice(2));
const args = scope.rest;
const dry = args.includes("--dry-run");
const name = args.find((a) => !a.startsWith("--")) ?? process.env.PRESET;
const hubUrl = process.env.HUB_URL?.replace(/\/+$/, "");
const token = process.env.EVO_HUB_TOKEN;
if (!name || !process.env.CONTROL_DATABASE_URL || (!dry && (!hubUrl || !token))) {
  console.error(`usage: CONTROL_DATABASE_URL=... HUB_URL=... EVO_HUB_TOKEN=... pnpm kg:sync <preset directory name under presets/> [--dry-run] [${ORG_USAGE}]`);
  process.exit(2);
}
const preset = await loadPreset(path.resolve("presets", name));
let failed = 0;
let ops: Ops | null = null;
if (!dry) {
  const hub = (p: string, init: RequestInit) => hubFetch(hubUrl!, token!, p, init);
  ops = { hub, login: await opsLogin(hub) };
}
try {
  const errored = await forEachOrg(await scope.orgs(), async (org, orgDb) => {
    const db = orgDb as never;
    for (const brand of preset.brands) {
      const space = await graphSpace(db, brand.slug);
      if (!space || !space.hubProject) {
        console.log(`${org.slug}/${brand.slug}: ${space ? "no hubProject" : "not seeded"}, skipped`);
        continue;
      }
      if (dry) {
        console.log(`${org.slug}/${brand.slug}: would ${space.chatId ? `reconcile chat ${space.chatId}` : "create its audience chat"} and sync on ${space.hubProject}`);
        continue;
      }
      try {
        const chat = await prepareSpaceChat(db, ops!, space);
        const r = chat.reconciled;
        const replaced = chat.replaced ? `, replacing chat ${chat.replaced.chatId} made by ${chat.replaced.createdBy || "someone else"}` : "";
        console.log(
          `${org.slug}/${brand.slug}: chat ${chat.chatId} ${chat.created ? `created${replaced}` : `+${r?.added.length ?? 0} -${r?.removed.length ?? 0}`}`,
        );
        for (const n of r?.notAdded ?? []) console.error(`${org.slug}/${brand.slug}: ${n.login} not added to chat ${chat.chatId} (${n.status})`);
        for (const n of r?.notRevoked ?? []) {
          failed += 1;
          console.error(`${org.slug}/${brand.slug}: access not revoked: ${n.login} left the space but stays in chat ${chat.chatId} (${n.status})`);
        }
        const result = await syncSpaceGraph(db, ops!.hub, space);
        const by = (a: string) => result.outcomes.filter((o) => o.action === a).length;
        console.log(`${org.slug}/${brand.slug}: ${result.documents} documents, ${by("written")} written, ${by("unchanged")} unchanged, ${by("failed")} failed`);
        if (result.status === "unavailable") {
          failed += 1;
          console.error(`${org.slug}/${brand.slug}: ${result.message} (${result.route}, ${result.code})`);
        }
        if (chat.replaced && (result.status !== "done" || by("failed") > 0)) {
          failed += 1;
          console.error(`${org.slug}/${brand.slug}: access not revoked: documents not rewritten still name chat ${chat.replaced.chatId}`);
        }
      } catch (e) {
        failed += 1;
        console.error(`${org.slug}/${brand.slug}: ${e instanceof Error ? e.message : String(e)}`);
      }
    }
  });
  failed += errored;
} catch (e) {
  failed += 1;
  console.error(e instanceof Error ? e.message : String(e));
} finally {
  await closeAll();
}
process.exit(failed ? 1 : 0);
