import { NextResponse } from "next/server";
import { translate } from "../i18n";
import { NoOrgContextError, type Org } from "./context";
import { currentOrg } from "./request";

// An organization signed up on the root domain works from the moment its address is verified, its AI aside: crew,
// task runs, prompts, connectors, Flow and Video chat wait for the platform's approval (src/lib/platform/approve.ts),
// which gives it its hub app, project and budget. Each of those routes asks aiClosed() first.

export const PENDING_APPROVAL = "ORG_PENDING_APPROVAL";

/** Whether the organization's AI is open: it is active. */
export const aiOpen = (org: Pick<Org, "status">) => org.status === "active";

/** The answer of an AI route while the organization waits for approval, in both languages. */
export function pendingApproval(): NextResponse {
  const message = { vi: translate("vi", "org.pendingApproval"), en: translate("en", "org.pendingApproval") };
  return NextResponse.json({ error: `${message.vi} / ${message.en}`, code: PENDING_APPROVAL, message }, { status: 403 });
}

/** The refusal of an AI route for the request's organization, or null when its AI is open (or there is no
 * organization: the route's own guard answers that). */
export async function aiClosed(): Promise<NextResponse | null> {
  let org: Org;
  try {
    org = await currentOrg();
  } catch (e) {
    if (e instanceof NoOrgContextError) return null;
    throw e;
  }
  return aiOpen(org) ? null : pendingApproval();
}
