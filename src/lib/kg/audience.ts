import type { HubCall } from "../dlp";
import { HubError } from "../hub";

// The audience of a brand space's documents is the space's hub group chat: a reader sees a node whose audience is
// chat:<id> only while they are in that chat. So the chat's people are kept equal to the space's members: whoever
// joins the space is added, whoever leaves is removed. The hub lets only the chat's creator remove someone else
// (evo_agents/hub/server/chat_members.py::remove_person), so the chat is made, and its people changed, only by the
// workspace's ops identity (EVO_HUB_TOKEN), never by a person's session. A chat some person made is not ours to
// reconcile: it is replaced by one the ops identity makes. A removal the hub refuses is reported as access not
// revoked, never as done.

export interface HubChat {
  id: number;
  title: string;
  created_by?: string;
  people: { login: string }[];
}

/** The ops identity: its hub calls and its login, which is the creator of every audience chat it makes. */
export interface Ops {
  hub: HubCall;
  login: string;
}

const json = { "Content-Type": "application/json" };
const lower = (s: string) => s.toLowerCase();

/** The login the ops token stands for: GET /v1/auth/whoami. */
export async function opsLogin(hub: HubCall): Promise<string> {
  const res = await hub("/v1/auth/whoami", { method: "GET" });
  if (!res.ok) throw new HubError(res.status, `the hub refused the ops identity (${res.status})`);
  return ((await res.json()) as { login: string }).login;
}

/** Create the space's group chat with its members; the caller stores the id on the space. */
export async function createSpaceChat(hub: HubCall, title: string, logins: string[]): Promise<HubChat> {
  const res = await hub("/v1/chats", {
    method: "POST",
    headers: json,
    body: JSON.stringify({ title, people: [...new Set(logins)], agents: [] }),
  });
  if (!res.ok) throw new HubError(res.status, `the hub refused the space's group chat (${res.status})`);
  return (await res.json()) as HubChat;
}

async function readChat(hub: HubCall, chatId: number): Promise<HubChat> {
  const got = await hub(`/v1/chats/${chatId}`, { method: "GET" });
  if (!got.ok) throw new HubError(got.status, `the hub refused the space's group chat (${got.status})`);
  return (await got.json()) as HubChat;
}

export interface Reconciled {
  added: string[];
  removed: string[];
  /** Members the hub would not add, with its status: they cannot read the space's graph yet. */
  notAdded: { login: string; status: number }[];
  /** People who left the space and that the hub would not take out of the chat: access not revoked. */
  notRevoked: { login: string; status: number }[];
}

/** Add the members missing from the chat and remove the people who are no longer members. Logins compare case-blind.
 * Only the ops identity stays whatever the space says; a creator who is not it is removed like anyone else. */
export async function reconcileMembers(ops: Ops, chatId: number, logins: string[], chat?: HubChat): Promise<Reconciled> {
  const current = chat ?? (await readChat(ops.hub, chatId));
  const inChat = new Map(current.people.map((p) => [lower(p.login), p.login]));
  const wanted = new Map(logins.map((l) => [lower(l), l]));
  const out: Reconciled = { added: [], removed: [], notAdded: [], notRevoked: [] };

  for (const [key, login] of wanted) {
    if (inChat.has(key) || key === lower(ops.login)) continue;
    const res = await ops.hub(`/v1/chats/${chatId}/people/${encodeURIComponent(login)}`, { method: "PUT" });
    if (res.ok) out.added.push(login);
    else out.notAdded.push({ login, status: res.status });
  }
  for (const [key, login] of inChat) {
    if (wanted.has(key) || key === lower(ops.login)) continue;
    const res = await ops.hub(`/v1/chats/${chatId}/people/${encodeURIComponent(login)}`, { method: "DELETE" });
    // 404: already gone, which is what was wanted.
    if (res.ok || res.status === 404) out.removed.push(login);
    else out.notRevoked.push({ login, status: res.status });
  }
  return out;
}

export interface ChatState {
  chatId: number;
  created: boolean;
  /** The chat a person made that this one replaces: its people keep it, but the space's documents leave it at the
   * next write of the space's documents. */
  replaced?: { chatId: number; createdBy: string };
  reconciled: Reconciled | null;
}

/** The space's audience chat as the ops identity's own: made when the space has none or when the one it has was made
 * by someone else (whose chat the ops identity can never take people out of), reconciled otherwise. */
export async function ensureAudienceChat(ops: Ops, title: string, chatId: number | null, logins: string[]): Promise<ChatState> {
  let replaced: ChatState["replaced"];
  if (chatId) {
    const chat = await readChat(ops.hub, chatId);
    if (chat.created_by && lower(chat.created_by) === lower(ops.login)) {
      return { chatId, created: false, reconciled: await reconcileMembers(ops, chatId, logins, chat) };
    }
    replaced = { chatId, createdBy: chat.created_by ?? "" };
  }
  const made = await createSpaceChat(ops.hub, title, logins);
  return { chatId: made.id, created: true, ...(replaced ? { replaced } : {}), reconciled: null };
}

export type Follow = "synced" | "no-chat" | "not-added" | "not-revoked";

/** One person joins or leaves the space: the chat follows, as the ops identity. Without one, or when the hub refuses,
 * a removal is `not-revoked`: the person still reads the space's graph until `pnpm kg:sync` fixes the chat. */
export async function setChatMember(ops: Ops | null, chatId: number, login: string, present: boolean): Promise<Follow> {
  const failed = present ? "not-added" : "not-revoked";
  if (!ops) return failed;
  if (!present && lower(login) === lower(ops.login)) return "synced";
  let res: Response;
  try {
    res = await ops.hub(`/v1/chats/${chatId}/people/${encodeURIComponent(login)}`, { method: present ? "PUT" : "DELETE" });
  } catch {
    return failed;
  }
  return res.ok || (!present && res.status === 404) ? "synced" : failed;
}
