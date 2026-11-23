import { verify } from "./hmac";
import type { EventBus, HubEvent } from "./events";

export interface WebhookDeps {
  secret: string;
  bus: EventBus;
  now?: () => number;
}

/** Receive one hub Outbound Webhook: check the HMAC and the timestamp, drop a repeat, publish the event. */
export async function receiveWebhook(req: Request, deps: WebhookDeps): Promise<Response> {
  const body = await req.text();
  const now = (deps.now?.() ?? Date.now()) / 1000;
  const ok = verify(
    deps.secret,
    req.headers.get("x-evo-timestamp"),
    body,
    req.headers.get("x-evo-signature"),
    now,
  );
  if (!ok) return Response.json({ error: "bad signature" }, { status: 401 });
  let event: HubEvent;
  try {
    event = JSON.parse(body) as HubEvent;
  } catch {
    return Response.json({ error: "bad body" }, { status: 400 });
  }
  const fresh = deps.bus.publish(event, now * 1000);
  return Response.json({ ok: true, duplicate: !fresh });
}
