import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { ApproveScreen } from "@/components/thread/ApproveScreen";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// The sign-off of a campaign, laid out for a phone.
export default async function ApprovePage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  return (
    <Frame bleed>
      <ApproveScreen campaign={(await params).id} />
    </Frame>
  );
}
