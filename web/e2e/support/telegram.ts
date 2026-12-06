import { randomInt } from "node:crypto";

import { STACK_URL } from "./env";

export function newChatId(): number {
  return randomInt(100_000_000, 2_000_000_000);
}

export function codeOf(url: string): string {
  const code = new URL(url).searchParams.get("start");
  if (!code) throw new Error(`no start code in ${url}`);
  return code;
}

export async function pressStart(code: string, chatId: number, username: string): Promise<string> {
  const response = await fetch(`${STACK_URL}/telegram/start`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ code, chat_id: chatId, username }),
  });
  if (!response.ok) throw new Error(`hub_stack /telegram/start: ${response.status} ${await response.text()}`);
  const answer = (await response.json()) as { outcome: string };
  return answer.outcome;
}
