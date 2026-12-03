import { AuthCard } from "@/components/auth/AuthForms";
import { VerifySignup } from "@/components/platform/PlatformForms";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** The page the sign-up's link opens: it verifies the address and makes the workspace. */
export default async function VerifySignupPage({ searchParams }: { searchParams: Promise<{ token?: string }> }) {
  const { t } = await serverPrefs();
  const { token } = await searchParams;
  return (
    <AuthCard title={t("signup.verify.title")}>
      <VerifySignup token={typeof token === "string" ? token : ""} />
    </AuthCard>
  );
}
