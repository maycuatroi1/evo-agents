import { db } from "@/db/client";
import { pgPublisher } from "@/lib/deliveries";
import { currentOrg } from "@/lib/tenant/request";
import { receiveWebhook } from "@/lib/webhook";

// The hub's Outbound Webhooks of the organization's project, on the organization's own host: checked with the
// organization's webhook secret, stored once by delivery id, whichever replica the hub reaches, and notified to every
// replica's browsers (src/lib/deliveries.ts).
export async function POST(req: Request) {
  const org = await currentOrg();
  if (!org.webhookSecret) return Response.json({ error: "this organization has no webhook" }, { status: 404 });
  return receiveWebhook(req, { secret: org.webhookSecret, bus: pgPublisher(db()) });
}
