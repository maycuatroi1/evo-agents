import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { AuthCard, SecurityPanel } from "@/components/auth/AuthForms";
import { Frame } from "@/components/frame/Frame";
import { db } from "@/db/client";
import { hasPassword } from "@/lib/auth/accounts";
import { authFor } from "@/lib/auth/instance";
import { mfaRequired } from "@/lib/auth/resolve";
import { serverPrefs } from "@/lib/i18n/server";
import { resolveSession } from "@/lib/session";
import { currentOrg } from "@/lib/tenant/request";

export const dynamic = "force-dynamic";

/** The person's password and two-step verification. Open to a member the organization holds at MFA setup too. */
export default async function SecurityPage() {
  const { t } = await serverPrefs();
  const r = await resolveSession();
  if (!r) redirect("/sign-in");
  const signedIn = await authFor(await currentOrg()).api.getSession({ headers: await headers() });
  if (!signedIn) redirect("/sign-in");
  const [password, required] = await Promise.all([hasPassword(db(), signedIn.user.id), mfaRequired(db())]);
  const panel = <SecurityPanel hasPassword={password} twoFactor={!!signedIn.user.twoFactorEnabled} required={required} />;
  if (r.kind === "mfa-setup") {
    return <AuthCard title={t("security.title")}>{panel}</AuthCard>;
  }
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[820px] flex-col gap-5">
        <h1 className="m-0 text-2xl font-semibold">{t("security.title")}</h1>
        {panel}
      </div>
    </Frame>
  );
}
