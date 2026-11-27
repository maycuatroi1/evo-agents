import { redirect } from "next/navigation";
import { ConnectorsScreen } from "@/components/connectors/ConnectorsScreen";
import { Frame } from "@/components/frame/Frame";
import { config } from "@/lib/config";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** Connectors: every outside model the crew may call, its approvals, keys, brand spaces, routes and usage. Admins. */
export default async function ConnectorsPage() {
  const { t, login, hubAdmin } = await serverPrefs();
  if (!login) redirect("/");
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-5">
        <div>
          <h1 className="m-0 text-2xl font-semibold">{t("page.connectors")}</h1>
          <p className="mt-2 max-w-prose text-ink-2">{t("conn.lead")}</p>
        </div>
        {hubAdmin ? <ConnectorsScreen hubUrl={config().hubUrl} /> : <p role="alert" className="m-0 text-ink-2">{t("conn.adminsOnly")}</p>}
      </div>
    </Frame>
  );
}
