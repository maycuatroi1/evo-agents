import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { PilotScreen } from "@/components/pilot/PilotScreen";
import { serverPrefs } from "@/lib/i18n/server";

export const dynamic = "force-dynamic";

/** Pilot: the brand spaces and dates of a trial, the baseline of the old process, the targets, and the measures read
 * against them with a CSV and a printable report. Admins. */
export default async function PilotPage() {
  const { t, login, admin } = await serverPrefs();
  if (!login) redirect("/");
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-5">
        {admin ? (
          <PilotScreen />
        ) : (
          <>
            <h1 className="m-0 text-2xl font-semibold">{t("page.pilot")}</h1>
            <p role="alert" className="m-0 text-ink-2">
              {t("pilot.denied")}
            </p>
          </>
        )}
      </div>
    </Frame>
  );
}
