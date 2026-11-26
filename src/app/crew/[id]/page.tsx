import { notFound, redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { CrewScreen } from "@/components/crew/CrewScreen";
import { atLeast, roleIn } from "@/db/access";
import { db } from "@/db/client";
import { loadCampaign } from "@/lib/create/store";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// The Crew screen of one campaign. A viewer of its space follows the run; a member can start, stop and resume it,
// answer what it waits on and send the agents messages.
export default async function CrewPage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  const campaign = await loadCampaign(db(), (await params).id);
  if (!campaign) notFound();
  const role = await roleIn(db(), session.login, campaign.space);
  if (!role) notFound();
  return (
    <Frame bleed>
      <CrewScreen id={campaign.id} sop={campaign.sop} canAct={atLeast(role, "member")} hubReady={Boolean(campaign.hubProject)} />
    </Frame>
  );
}
