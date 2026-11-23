import { redirect } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { Desk } from "@/components/create/Desk";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function DeskPage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  return (
    <AppShell login={session.login}>
      <Desk id={(await params).id} />
    </AppShell>
  );
}
