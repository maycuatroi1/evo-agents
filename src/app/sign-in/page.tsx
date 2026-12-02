import { redirect } from "next/navigation";
import { AuthCard, SignInForm } from "@/components/auth/AuthForms";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** Sign-in on the organization's subdomain: email and password (then TOTP when set), or the company's SSO. */
export default async function SignInPage() {
  const { t, login } = await serverPrefs();
  if (login) redirect("/");
  return (
    <AuthCard title={t("auth.signIn.title")} lead={t("signin.lead")}>
      <SignInForm sso />
    </AuthCard>
  );
}
