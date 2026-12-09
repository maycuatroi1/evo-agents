import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { AskBox } from "@/components/thread/AskBox";
import { threadGroups } from "@/components/thread/groups";
import { ThreadList } from "@/components/ui/ThreadList";
import { db } from "@/db/client";
import { spacesOf } from "@/lib/create/spaces";
import { seedFrom } from "@/lib/kg/seed";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";
import { inboxOf } from "@/lib/thread/inbox";

export const dynamic = "force-dynamic";

// The threads: every campaign of the person's spaces, grouped by what needs them, and the box for a new one.
export default async function ThreadsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const seed = seedFrom((await searchParams).seed);
  const session = await currentSession();
  if (!session) redirect("/");
  const [spaces, inbox, { t }] = await Promise.all([spacesOf(db(), session.login), inboxOf(db(), session.login), serverPrefs()]);
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[960px] flex-col gap-6">
        <h1 className="m-0 text-2xl font-semibold">{t("nav.threads")}</h1>
        <AskBox spaces={spaces} initialText={seed} />
        <div className="rounded-[14px] border border-line">
          <ThreadList groups={threadGroups(t, inbox.threads)} />
        </div>
      </div>
    </Frame>
  );
}
