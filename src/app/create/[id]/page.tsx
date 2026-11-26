import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { Desk } from "@/components/create/Desk";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function DeskPage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  return (
    <Frame>
      <div className="mx-auto w-full max-w-[1440px]">
        <Desk id={(await params).id} />
      </div>
    </Frame>
  );
}
