import { closeControlDb, controlDb } from "../src/db/control/client";
import { deleteProviderKey, isPlatformProvider, PLATFORM_PROVIDER_IDS, PLATFORM_PROVIDERS, putProviderKey } from "../src/lib/platform/provider-keys";
import { masterKeysFrom } from "../src/lib/tenant/keys";

// pnpm platform:key <provider> --by <admin>: store the platform's key of a provider, or replace it, sealed under the
// platform's master key in the control plane. The key is read from the first line of standard input (Kling's as
// accessKey:secretKey or JSON), e.g. from the hub secret the provider names, and never printed.
// pnpm platform:key <provider> --delete: remove it; the organizations' connectors without a key of their own go back
// to sandbox mode.
const args = process.argv.slice(2);
const provider = args[0];
const at = args.indexOf("--by");
const by = at >= 0 ? args[at + 1]?.trim() : undefined;
const remove = args.includes("--delete");
if (!provider || !isPlatformProvider(provider) || !process.env.CONTROL_DATABASE_URL || (!remove && !by)) {
  const names = PLATFORM_PROVIDER_IDS.map((p) => `${p} (hub secret ${PLATFORM_PROVIDERS[p].secret})`).join(", ");
  console.error(`usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... pnpm platform:key <provider> --by <admin> < key, or --delete; providers: ${names}`);
  process.exit(2);
}

async function readLine(): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const c of process.stdin) {
    chunks.push(c as Buffer);
    if (Buffer.concat(chunks).includes(10)) break;
  }
  return Buffer.concat(chunks).toString("utf8").split(/\r?\n/)[0] ?? "";
}

let code = 0;
try {
  if (remove) {
    console.log(`${provider}: ${(await deleteProviderKey(controlDb(), provider)) ? "removed" : "no key held"}`);
  } else {
    const { replaced } = await putProviderKey(controlDb(), masterKeysFrom(), provider, await readLine(), by!);
    console.log(`${provider}: key ${replaced ? "replaced" : "stored"}, sealed, approved by ${by}`);
  }
} catch (e) {
  code = 1;
  console.error(`${provider}: ${e instanceof Error ? e.message : String(e)}`);
} finally {
  await closeControlDb();
}
process.exit(code);
