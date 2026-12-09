import { cookies, headers } from "next/headers";
import { notFound } from "next/navigation";
import { AuthCard } from "@/components/auth/AuthForms";
import { PlatformConsole, PlatformSignIn } from "@/components/platform/PlatformForms";
import { controlDb } from "@/db/control/client";
import { serverPrefs } from "@/lib/i18n/server";
import { PLATFORM_COOKIE, platformAdminOf } from "@/lib/platform/admins";
import { DEFAULT_BUDGET_USD, listOrgs } from "@/lib/platform/approve";
import { listProviderKeys } from "@/lib/platform/provider-keys";
import { ORG_HEADER } from "@/lib/tenant/host";

export const dynamic = "force-dynamic";

/** The platform console, on the root domain: its admins sign in with a password and TOTP, then approve or suspend the
 * organizations signed up. */
export default async function PlatformPage() {
  if ((await headers()).get(ORG_HEADER)) notFound();
  const { t } = await serverPrefs();
  const admin = await platformAdminOf(controlDb(), (await cookies()).get(PLATFORM_COOKIE)?.value);
  if (!admin) {
    return (
      <AuthCard title={t("platform.title")} lead={t("platform.signIn.lead")}>
        <PlatformSignIn />
      </AuthCard>
    );
  }
  const orgs = (await listOrgs(controlDb())).map((o) => ({
    slug: o.slug,
    name: o.name,
    status: o.status,
    createdAt: o.createdAt.toISOString(),
    platformKeysOn: o.platformKeysOn,
    platformCapUsd: o.platformCapUsd,
  }));
  const keys = (await listProviderKeys(controlDb())).map((k) => ({ provider: k.provider, name: k.name, secret: k.secret, present: k.present, approvedBy: k.approvedBy }));
  return (
    <main className="mx-auto flex w-full max-w-4xl flex-col gap-5 p-6">
      <h1 className="m-0 font-serif text-3xl font-medium leading-tight">{t("platform.title")}</h1>
      <PlatformConsole email={admin.email} orgs={orgs} defaultBudget={DEFAULT_BUDGET_USD} keys={keys} />
    </main>
  );
}
