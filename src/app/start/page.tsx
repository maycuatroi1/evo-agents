import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { buttonClass } from "@/components/ui/Button";
import { serverPrefs } from "@/lib/i18n/server";
import { requestHost, SLUG, workspaceUrl } from "@/lib/tenant/host";
import { config } from "@/lib/config";

export const dynamic = "force-dynamic";

// The root domain's front page: a person names their organization and goes to its subdomain, where they sign in. It
// reads no organization's data: whether the name exists is for the subdomain to answer.
export default async function Start({ searchParams }: { searchParams: Promise<{ org?: string }> }) {
  const { t } = await serverPrefs();
  const given = (await searchParams).org?.trim().toLowerCase();
  const valid = given !== undefined && SLUG.test(given);
  if (valid) {
    const h = await headers();
    const scheme = h.get("x-forwarded-proto")?.split(",")[0]?.trim() === "http" ? "http" : "https";
    redirect(workspaceUrl(given, config().rootDomain, requestHost(h), scheme));
  }
  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <form method="get" action="/start" className="flex w-full max-w-md flex-col items-start gap-5">
        <span aria-hidden className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-signal text-sm font-bold text-on-signal">
          CW
        </span>
        <h1 className="m-0 font-serif text-4xl font-medium leading-tight tracking-[-0.01em]">{t("app.name")}</h1>
        <p className="m-0 text-ink-2">{t("start.lead")}</p>
        <label className="flex w-full flex-col gap-2">
          <span className="text-sm text-ink-2">{t("start.label")}</span>
          <input
            name="org"
            defaultValue={given ?? ""}
            required
            autoComplete="organization"
            autoCapitalize="none"
            spellCheck={false}
            pattern="[a-z][a-z0-9\-]{1,35}"
            aria-invalid={given !== undefined && !valid}
            aria-describedby={given !== undefined && !valid ? "start-invalid" : undefined}
            className="h-11 w-full rounded-[10px] border border-line bg-surface px-3"
          />
        </label>
        {given !== undefined && !valid ? (
          <p id="start-invalid" role="alert" className="m-0 text-sm text-bad">
            {t("start.invalid")}
          </p>
        ) : null}
        <button type="submit" className={buttonClass("primary", "md", "h-11 px-5")}>
          {t("start.action")}
        </button>
      </form>
    </main>
  );
}
