import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { CampaignList } from "@/components/create/CampaignList";
import { db } from "@/db/client";
import { spacesOf } from "@/lib/create/spaces";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function CreatePage() {
  const session = await currentSession();
  if (!session) redirect("/");
  const [spaces, { t }] = await Promise.all([spacesOf(db(), session.login), serverPrefs()]);
  return (
    <Frame>
      <div className="mx-auto w-full max-w-[1280px]">
        <h1 className="m-0 text-2xl font-semibold">{t("page.campaigns")}</h1>
        <CampaignList spaces={spaces} />
      </div>
    </Frame>
  );
}
