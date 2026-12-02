import { db } from "@/db/client";
import { AuthCard, InviteAcceptForm } from "@/components/auth/AuthForms";
import { AccessError } from "@/lib/access/store";
import { invitePage } from "@/lib/auth/invites";
import { config } from "@/lib/config";
import type { MessageKey } from "@/lib/i18n";
import { serverPrefs } from "@/lib/i18n/server";
import { NoOrgContextError } from "@/lib/tenant/context";
import { currentOrg } from "@/lib/tenant/request";

export const dynamic = "force-dynamic";

/** Where an invitation link lands, on the organization's subdomain: the person sets a password, or continues through
 * the organization's SSO when it requires SSO. A link that was used, revoked, expired or made for another organization
 * reads the same. */
export default async function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { t } = await serverPrefs();
  const { token } = await params;
  let invite: Awaited<ReturnType<typeof invitePage>> | null = null;
  try {
    invite = await invitePage(db(), await currentOrg(), config().sessionKey, token);
  } catch (e) {
    if (!(e instanceof AccessError) && !(e instanceof NoOrgContextError)) throw e;
  }
  if (!invite) {
    return (
      <AuthCard title={t("auth.signIn.title")}>
        <p role="alert" className="m-0 text-ink-2">
          {t("invite.invalid")}
        </p>
        <a href="/sign-in" className="text-sm">
          {t("auth.back")}
        </a>
      </AuthCard>
    );
  }
  const role = t(`acc.role.${invite.role}` as MessageKey);
  return (
    <AuthCard title={t("invite.title", { org: invite.org })} lead={t("invite.lead", { role, email: invite.email })}>
      <InviteAcceptForm token={token} name={invite.name} sso={invite.sso ? t("invite.sso", { org: invite.org }) : null} />
    </AuthCard>
  );
}
