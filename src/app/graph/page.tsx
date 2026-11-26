import { redirect } from "next/navigation";
import { Frame } from "@/components/frame/Frame";
import { GraphScreen } from "@/components/graph/GraphScreen";
import { atLeast } from "@/db/access";
import { db } from "@/db/client";
import { serverPrefs } from "@/lib/i18n/server";
import { graphContext } from "@/lib/kg/context";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function Page({ searchParams }: { searchParams: Promise<{ project?: string }> }) {
  const session = await currentSession();
  if (!session) redirect("/");
  const [{ t }, { project: wanted }] = await Promise.all([serverPrefs(), searchParams]);
  const ctx = await graphContext(db(), session.login, wanted);
  const header = (
    <div className="min-w-0">
      <h1 className="m-0 truncate text-base font-semibold">{t("graph.title")}</h1>
      {ctx.project && (
        <p className="m-0 truncate text-xs text-ink-3">
          {t("graph.lead", { project: ctx.project })} {t("graph.youSee", { spaces: ctx.shown.map((s) => s.name).join(", ") })}
        </p>
      )}
    </div>
  );
  if (!ctx.spaces.length || !ctx.project) {
    return (
      <Frame header={header}>
        <p className="m-0 text-ink-3">{ctx.spaces.length ? t("graph.noProject") : t("space.none")}</p>
      </Frame>
    );
  }
  return (
    <Frame header={header} bleed>
      <GraphScreen
        project={ctx.project}
        spaces={ctx.shown.map((s) => ({ slug: s.slug, name: s.name, canSync: atLeast(s.role, "team_lead") }))}
      />
    </Frame>
  );
}
