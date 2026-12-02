import { config } from "../config";
import { mailer } from "../mail";
import type { Org } from "../tenant/context";
import type { InviteDeps } from "./invites";
import { orgBaseUrl } from "./keys";

/** What an invitation of this request's organization is sent with: the platform's mail, the link on its subdomain. */
export function inviteDeps(org: Org): InviteDeps {
  const cfg = config();
  return { sessionKey: cfg.sessionKey, baseUrl: orgBaseUrl(org, cfg), sendMail: mailer(cfg.mail, org.name) };
}
