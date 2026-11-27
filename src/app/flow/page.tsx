import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { db } from "@/db/client";
import { flowsOf } from "@/lib/flow/store";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// The Flow rail item: the campaigns of the person's spaces, each opening its canvas.
export default async function FlowIndex() {
  const session = await currentSession();
  if (!session) redirect("/");
  const [rows, { t }] = await Promise.all([flowsOf(db(), session.login), serverPrefs()]);
  return (
    <Frame>
      <div className="mx-auto w-full max-w-[1100px]">
        <h1 className="m-0 text-2xl font-semibold">{t("flow.index.title")}</h1>
        <p className="m-0 mt-1 text-sm text-muted">{t("flow.index.lead")}</p>
        <ul className="m-0 mt-5 list-none divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface p-0">
          {rows.length === 0 && <li className="p-4 text-sm text-muted">{t("flow.index.none")}</li>}
          {rows.map((r) => (
            <li key={r.id}>
              <a href={`/flow/${r.id}`} className="flex min-h-11 flex-wrap items-center justify-between gap-2 p-4 no-underline hover:bg-hover">
                <span className="min-w-0">
                  <span className="block font-medium text-ink">{r.title}</span>
                  <span className="block text-xs text-muted">{r.space}</span>
                </span>
                <span className="text-sm text-ink-2">{r.nodes ? t("flow.index.nodes", { count: r.nodes }) : t("flow.index.empty")}</span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </Frame>
  );
}
