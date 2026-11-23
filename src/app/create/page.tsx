import { redirect } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { CampaignList } from "@/components/create/CampaignList";
import { db } from "@/db/client";
import { spacesOf } from "@/lib/create/spaces";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function CreatePage() {
  const session = await currentSession();
  if (!session) redirect("/");
  const spaces = await spacesOf(db(), session.login);
  return (
    <AppShell login={session.login}>
      <h1 className="text-2xl font-semibold">Campaigns</h1>
      <CampaignList spaces={spaces} />
    </AppShell>
  );
}
