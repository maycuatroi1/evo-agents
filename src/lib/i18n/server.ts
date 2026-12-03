import { cookies } from "next/headers";
import { db } from "@/db/client";
import { can, isWorkspaceAdmin } from "../access/store";
import { currentSession } from "../session";
import { PREFS_COOKIE, readPrefs, type Prefs } from "../prefs";
import { translator, type Translate } from "./index";

/** The signed-in person's theme and language as the server renders the page, and the matching translator. */
export async function serverPrefs(): Promise<Prefs & { login: string | null; name: string | null; admin: boolean; hubAdmin: boolean; budget: boolean; t: Translate }> {
  const [jar, session] = await Promise.all([cookies(), currentSession()]);
  const login = session?.login ?? null;
  const prefs = readPrefs(jar.get(PREFS_COOKIE)?.value, login);
  const [admin, budget] = session ? await Promise.all([isWorkspaceAdmin(db(), session), can(db(), session, "budget").then((r) => r.allowed)]) : [false, false];
  // hubAdmin (the connector keys and routing screens) is Session.admin, the organization's own admin role: the hub's
  // admin flag plays no part. An admin of the app runs the Access screen; the Budgets screen is for whoever holds the
  // budget permission.
  return { ...prefs, login, name: session?.name || login, admin, hubAdmin: session?.admin ?? false, budget, t: translator(prefs.locale) };
}
