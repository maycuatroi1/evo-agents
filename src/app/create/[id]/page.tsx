import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { Desk } from "@/components/thread/Desk";
import { threadGroups } from "@/components/thread/groups";
import { db } from "@/db/client";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";
import { inboxOf } from "@/lib/thread/inbox";

export const dynamic = "force-dynamic";

export default async function DeskPage({ params }: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  const [{ id }, inbox, { t }] = await Promise.all([params, inboxOf(db(), session.login), serverPrefs()]);
  return (
    <Frame bleed fill>
      <Desk campaign={id} mode="desk" groups={threadGroups(t, inbox.threads)} />
    </Frame>
  );
}
