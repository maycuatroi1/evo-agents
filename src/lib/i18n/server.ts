import { cookies } from "next/headers";
import { db } from "@/db/client";
import { isWorkspaceAdmin } from "../access/store";
import { currentSession } from "../session";
import { PREFS_COOKIE, readPrefs, type Prefs } from "../prefs";
import { translator, type Translate } from "./index";

/** The signed-in person's theme and language as the server renders the page, and the matching translator. */
export async function serverPrefs(): Promise<Prefs & { login: string | null; name: string | null; admin: boolean; hubAdmin: boolean; t: Translate }> {
  const [jar, session] = await Promise.all([cookies(), currentSession()]);
  const login = session?.login ?? null;
  const prefs = readPrefs(jar.get(PREFS_COOKIE)?.value, login);
  const admin = session ? await isWorkspaceAdmin(db(), session) : false;
  // The connector keys and routing stay with the hub's admins; an admin of the app runs the Access screen.
  return { ...prefs, login, name: session?.name || login, admin, hubAdmin: session?.admin ?? false, t: translator(prefs.locale) };
}
