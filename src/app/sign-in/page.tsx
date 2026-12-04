import { redirect } from "next/navigation";
import { AuthCard, SignInForm } from "@/components/auth/AuthForms";
import { ssoErrorKey } from "@/lib/auth/sso-error";
import { authFor } from "@/lib/auth/instance";
import { config } from "@/lib/config";
import { serverPrefs } from "@/lib/i18n/server";
import { currentOrg } from "@/lib/tenant/request";

export const dynamic = "force-dynamic";

/** Whether the organization offers its company sign-in: a connection turned on, or the dev stand-in. */
async function ssoOffered(): Promise<boolean> {
  if (config().sso === "dev") return true;
  try {
    const auth = authFor(await currentOrg());
    await auth.ssoRegistry.refresh();
    return auth.ssoRegistry.anyEnabled().length > 0;
  } catch {
    return false;
  }
}

/** Sign-in on the organization's subdomain: email and password (then TOTP when set), or the company's SSO. An SSO
 * sign-in that failed comes back here with ?error=<code>. */
export default async function SignInPage({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  const { t, login } = await serverPrefs();
  if (login) redirect("/");
  const { error } = await searchParams;
  return (
    <AuthCard title={t("auth.signIn.title")} lead={t("signin.lead")}>
      <SignInForm sso={await ssoOffered()} initialError={ssoErrorKey(typeof error === "string" ? error : undefined)} />
    </AuthCard>
  );
}
