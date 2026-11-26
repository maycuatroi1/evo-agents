import { config } from "../config";
import { hubFetch } from "../hub";
import { opsLogin, type Ops } from "./audience";

// The workspace's ops identity on the hub, from EVO_HUB_TOKEN: the one that makes and changes the spaces' audience
// chats. Its login is read once per process; the token itself is never logged.

let login: Promise<string> | undefined;

/** The ops identity, or null when the app has no EVO_HUB_TOKEN. */
export async function opsIdentity(): Promise<Ops | null> {
  const { hubUrl, opsToken } = config();
  if (!opsToken) return null;
  const hub: Ops["hub"] = (path, init) => hubFetch(hubUrl, opsToken, path, init);
  login ??= opsLogin(hub).catch((e: unknown) => {
    login = undefined;
    throw e;
  });
  return { hub, login: await login };
}
