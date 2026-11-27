import { redirect } from "next/navigation";
import { FlowEditor } from "@/components/flow/FlowEditor";
import { Frame } from "@/components/frame/Frame";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function FlowPage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  return (
    <Frame bleed>
      <FlowEditor id={(await params).id} />
    </Frame>
  );
}
