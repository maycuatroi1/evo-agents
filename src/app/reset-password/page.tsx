import { AuthCard, ResetForm } from "@/components/auth/AuthForms";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** Where a reset link lands (Better Auth checks the token, then sends ?token=..., or ?error=INVALID_TOKEN). */
export default async function ResetPasswordPage({ searchParams }: { searchParams: Promise<{ token?: string; error?: string }> }) {
  const { t } = await serverPrefs();
  const { token, error } = await searchParams;
  return (
    <AuthCard title={t("auth.reset.title")}>
      <ResetForm token={!error && token ? token : null} />
      <a href="/sign-in" className="text-sm">
        {t("auth.back")}
      </a>
    </AuthCard>
  );
}
