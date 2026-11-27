import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { Desk } from "@/components/thread/Desk";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// Execute: the same thread opened on the production formats, the artifact wide beside the log.
export default async function ExecutePage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  return (
    <Frame bleed fill>
      <Desk campaign={(await params).id} mode="execute" groups={[]} />
    </Frame>
  );
}
