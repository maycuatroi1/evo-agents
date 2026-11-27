import { redirect } from "next/navigation";
import { BudgetsScreen } from "@/components/budgets/BudgetsScreen";
import { Frame } from "@/components/frame/Frame";
import { db } from "@/db/client";
import { can } from "@/lib/access/store";
import { serverPrefs } from "@/lib/i18n/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Budgets: the limits on what flows, crews and Execute may spend, their alerts and overruns, and the ledger. For who
 * holds the budget permission. */
export default async function BudgetsPage() {
  const { t, login } = await serverPrefs();
  const session = await currentSession();
  if (!login || !session) redirect("/");
  const allowed = (await can(db(), session, "budget")).allowed;
  return (
    <Frame>
      <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-5">
        {allowed ? (
          <BudgetsScreen />
        ) : (
          <>
            <h1 className="m-0 text-2xl font-semibold">{t("page.budgets")}</h1>
            <p role="alert" className="m-0 text-ink-2">
              {t("bud.denied")}
            </p>
          </>
        )}
      </div>
    </Frame>
  );
}
