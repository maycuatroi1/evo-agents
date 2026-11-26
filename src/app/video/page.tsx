import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { db } from "@/db/client";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";
import { cutsOf } from "@/lib/video/store";

export const dynamic = "force-dynamic";

// The Video rail item: the campaigns of the person's spaces, each opening its cut.
export default async function VideoIndex() {
  const session = await currentSession();
  if (!session) redirect("/");
  const [rows, { t }] = await Promise.all([cutsOf(db(), session.login), serverPrefs()]);
  return (
    <Frame>
      <div className="mx-auto w-full max-w-[1100px]">
        <h1 className="m-0 text-2xl font-semibold">{t("video.index.title")}</h1>
        <p className="m-0 mt-1 text-sm text-muted">{t("video.index.lead")}</p>
        <ul className="m-0 mt-5 list-none divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface p-0">
          {rows.length === 0 && <li className="p-4 text-sm text-muted">{t("video.index.none")}</li>}
          {rows.map((r) => (
            <li key={r.id}>
              <a href={`/video/${r.id}`} className="flex min-h-11 flex-wrap items-center justify-between gap-2 p-4 no-underline hover:bg-hover">
                <span className="min-w-0">
                  <span className="block font-medium text-ink">{r.title}</span>
                  <span className="block text-xs text-muted">{r.space}</span>
                </span>
                <span className="text-sm text-ink-2">{r.shots ? t("video.index.cut", { count: r.shots, aspect: r.aspect ?? "9:16" }) : t("video.index.noCut")}</span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </Frame>
  );
}
