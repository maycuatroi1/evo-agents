import { AuthCard } from "@/components/auth/AuthForms";
import { SignupForm } from "@/components/platform/PlatformForms";
import { config } from "@/lib/config";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** Sign an organization up, on the root domain: its workspace opens once the address is verified, its AI once the
 * platform approves it. */
export default async function SignupPage() {
  const { t } = await serverPrefs();
  return (
    <AuthCard title={t("signup.title")} lead={t("signup.lead")}>
      <SignupForm rootDomain={config().rootDomain} />
    </AuthCard>
  );
}
