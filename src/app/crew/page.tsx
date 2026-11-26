import { desc, eq } from "drizzle-orm";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { db } from "@/db/client";
import { campaigns, members, spaceMembers, spaces, threads } from "@/db/schema";
import type { MessageKey } from "@/lib/i18n";
import { spacesOf } from "@/lib/create/spaces";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

const STATUSES = new Set(["idle", "running", "waiting", "stopped", "failed", "done"]);

// The crews of the campaigns in the person's brand spaces, each with the state its thread last recorded.
export default async function CrewIndexPage() {
  const session = await currentSession();
  if (!session) redirect("/");
  const [spaceList, rows, { t }] = await Promise.all([
    spacesOf(db(), session.login),
    db()
      .select({ id: campaigns.id, title: campaigns.title, space: spaces.name, state: threads.state })
      .from(spaceMembers)
      .innerJoin(members, eq(members.id, spaceMembers.memberId))
      .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
      .innerJoin(campaigns, eq(campaigns.spaceId, spaces.id))
      .leftJoin(threads, eq(threads.campaignId, campaigns.id))
      .where(eq(members.hubLogin, session.login))
      .orderBy(desc(campaigns.createdAt)),
    serverPrefs(),
  ]);
  const statusOf = (state: Record<string, unknown> | null) => {
    const s = (state?.crew as { status?: unknown } | undefined)?.status;
    return typeof s === "string" && STATUSES.has(s) ? s : "idle";
  };
  return (
    <Frame>
      <div className="mx-auto w-full max-w-[1080px]">
        <h1 className="m-0 text-2xl font-semibold">{t("page.crew")}</h1>
        <p className="mb-5 mt-1.5 text-sm text-ink-2">{t("crew.index.lead")}</p>
        {spaceList.length === 0 ? (
          <p className="text-sm text-ink-3">{t("crew.index.noSpace")}</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-ink-3">{t("crew.index.empty")}</p>
        ) : (
          <table className="w-full border-collapse overflow-hidden rounded-xl border border-line bg-panel text-left text-sm">
            <thead className="font-mono text-[11px] uppercase tracking-[.06em] text-ink-3">
              <tr>
                <th scope="col" className="border-b border-line px-4 py-2.5 font-normal">{t("crew.index.campaign")}</th>
                <th scope="col" className="border-b border-line px-4 py-2.5 font-normal">{t("crew.index.space")}</th>
                <th scope="col" className="border-b border-line px-4 py-2.5 font-normal">{t("crew.index.status")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-b border-line last:border-b-0">
                  <td className="px-4 py-3">
                    <Link href={`/crew/${r.id}`} className="font-medium">
                      {r.title}
                    </Link>
                  </td>
                  <td className="px-4 py-3 text-ink-2">{r.space}</td>
                  <td className="px-4 py-3 text-ink-2">{t(`crew.status.${statusOf(r.state)}` as MessageKey)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </Frame>
  );
}
