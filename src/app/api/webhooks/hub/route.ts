import { db } from "@/db/client";
import { config } from "@/lib/config";
import { pgPublisher } from "@/lib/deliveries";
import { receiveWebhook } from "@/lib/webhook";

// The hub's Outbound Webhooks: stored once by delivery id, whichever replica the hub reaches, and notified to every
// replica's browsers (src/lib/deliveries.ts).
export async function POST(req: Request) {
  return receiveWebhook(req, { secret: config().webhookSecret, bus: pgPublisher(db()) });
}
