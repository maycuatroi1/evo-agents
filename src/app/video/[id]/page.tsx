import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { VideoEditor } from "@/components/video/VideoEditor";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function VideoPage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  return (
    <Frame bleed>
      <VideoEditor id={(await params).id} />
    </Frame>
  );
}
