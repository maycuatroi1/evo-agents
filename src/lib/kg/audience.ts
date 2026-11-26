import type { HubCall } from "../dlp";
import { HubError } from "../hub";

// The audience of a brand space's documents is the space's hub group chat: a reader sees a node whose audience is
// chat:<id> only while they are in that chat. So the chat's people are kept equal to the space's members: whoever
// joins the space is added, whoever leaves is removed. The hub lets only the chat's creator remove someone else, so
// the creator (the workspace's ops session, scripts/kg-sync.ts) is the one that reconciles.

export interface HubChat {
  id: number;
  title: string;
  created_by?: string;
  people: { login: string }[];
}

const json = { "Content-Type": "application/json" };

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

export interface Reconciled {
  added: string[];
  removed: string[];
  /** Logins the hub would not add or remove, with its status: the space and the chat differ there until fixed. */
  refused: { login: string; status: number }[];
}

/** Add the members missing from the chat and remove the people who are no longer members. Logins compare case-blind.
 * `keep` are people who stay whatever the space says (the chat's creator). */
export async function reconcileMembers(
  hub: HubCall,
  chatId: number,
  logins: string[],
  keep: string[] = [],
): Promise<Reconciled> {
  const got = await hub(`/v1/chats/${chatId}`, { method: "GET" });
  if (!got.ok) throw new HubError(got.status, `the hub refused the space's group chat (${got.status})`);
  const chat = (await got.json()) as HubChat;
  const lower = (s: string) => s.toLowerCase();
  const inChat = new Map(chat.people.map((p) => [lower(p.login), p.login]));
  const wanted = new Map(logins.map((l) => [lower(l), l]));
  const kept = new Set([...keep, chat.created_by ?? ""].filter(Boolean).map(lower));
  const out: Reconciled = { added: [], removed: [], refused: [] };

  for (const [key, login] of wanted) {
    if (inChat.has(key)) continue;
    const res = await hub(`/v1/chats/${chatId}/people/${encodeURIComponent(login)}`, { method: "PUT" });
    if (res.ok) out.added.push(login);
    else out.refused.push({ login, status: res.status });
  }
  for (const [key, login] of inChat) {
    if (wanted.has(key) || kept.has(key)) continue;
    const res = await hub(`/v1/chats/${chatId}/people/${encodeURIComponent(login)}`, { method: "DELETE" });
    // 404: already gone, which is what was wanted.
    if (res.ok || res.status === 404) out.removed.push(login);
    else out.refused.push({ login, status: res.status });
  }
  return out;
}

/** One person joins or leaves the space: the chat follows. A 404 on a removal means they were not in it. */
export async function setChatMember(hub: HubCall, chatId: number, login: string, present: boolean): Promise<boolean> {
  const res = await hub(`/v1/chats/${chatId}/people/${encodeURIComponent(login)}`, { method: present ? "PUT" : "DELETE" });
  if (res.ok || (!present && res.status === 404)) return true;
  if (res.status === 403) return false;
  throw new HubError(res.status, `the hub refused the chat membership (${res.status})`);
}
