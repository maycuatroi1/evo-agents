import { AuthCard, ForgotForm } from "@/components/auth/AuthForms";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

export default async function ForgotPasswordPage() {
  const { t } = await serverPrefs();
  return (
    <AuthCard title={t("auth.forgot.title")} lead={t("auth.forgot.lead")}>
      <ForgotForm />
      <a href="/sign-in" className="text-sm">
        {t("auth.back")}
      </a>
    </AuthCard>
  );
}
