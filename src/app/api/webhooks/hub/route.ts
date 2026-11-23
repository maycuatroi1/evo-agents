import { config } from "@/lib/config";
import { bus } from "@/lib/events";
import { receiveWebhook } from "@/lib/webhook";

export async function POST(req: Request) {
  return receiveWebhook(req, { secret: config().webhookSecret, bus });
}
