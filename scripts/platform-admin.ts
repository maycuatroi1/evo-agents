import { closeControlDb, controlDb } from "../src/db/control/client";
import { createPlatformAdmin } from "../src/lib/platform/admins";
import { masterKeysFrom } from "../src/lib/tenant/keys";

// pnpm platform:admin <email>: make a platform admin of the console at the root domain, or give an existing one a new
// password and a new TOTP secret (their sessions end). The password is read from PLATFORM_ADMIN_PASSWORD, else from
// the first line of standard input, and never printed. The otpauth:// address for the admin's authenticator app is
// printed once, to be scanned or pasted there: it is the TOTP secret, so the terminal's scrollback should be cleared
// after. Nobody becomes a platform admin any other way.
const email = process.argv[2]?.trim();
if (!email || !process.env.CONTROL_DATABASE_URL) {
  console.error("usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... [PLATFORM_ADMIN_PASSWORD=...] pnpm platform:admin <email> (the password on stdin otherwise)");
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
  const password = process.env.PLATFORM_ADMIN_PASSWORD || (await readLine());
  const made = await createPlatformAdmin(controlDb(), masterKeysFrom(), { email, password });
  console.log(`${email}: platform admin ready. Add this to an authenticator app, then sign in at the console's /platform:`);
  console.log(made.otpauth);
} catch (e) {
  code = 1;
  console.error(`${email}: ${e instanceof Error ? e.message : String(e)}`);
} finally {
  await closeControlDb();
}
process.exit(code);
