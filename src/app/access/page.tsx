import { redirect } from "next/navigation";
import { AccessScreen } from "@/components/access/AccessScreen";
import { Frame } from "@/components/frame/Frame";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** Access: who may sign in, their roles and permission profiles, the IdP group mappings and the audit log. Admins. */
export default async function AccessPage() {
  const { t, login, admin } = await serverPrefs();
  if (!login) redirect("/");
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-5">
        {admin ? (
          <AccessScreen />
        ) : (
          <>
            <h1 className="m-0 text-2xl font-semibold">{t("page.access")}</h1>
            <p role="alert" className="m-0 text-ink-2">
              {t("acc.adminsOnly")}
            </p>
          </>
        )}
      </div>
    </Frame>
  );
}
