import { redirect } from "next/navigation";
import { AuthCard } from "@/components/auth/AuthForms";
import { Button } from "@/components/ui/Button";
import { serverPrefs } from "@/lib/i18n/server";
import { mcpOrg, oauthDeps, signedInMember } from "@/lib/mcp/http";
import { AUTHORIZE_PATH, authorizeParams, checkAuthorize } from "@/lib/mcp/oauth";

export const dynamic = "force-dynamic";

/** The consent screen: the signed-in person lets an assistant read the organization's knowledge as them, or not. */
export default async function McpConsentPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const raw = await searchParams;
  const params = authorizeParams(new URLSearchParams(Object.entries(raw).filter((e): e is [string, string] => typeof e[1] === "string")));
  const o = await mcpOrg();
  const member = await signedInMember(o.db);
  if (!member) redirect(`${AUTHORIZE_PATH}?${params}`);
  const { t } = await serverPrefs();
  const deps = oauthDeps(o);
  const checked = await checkAuthorize(params, deps);
  if (!checked.ok || member.status !== "active") {
    return (
      <AuthCard title={t("mcp.consent.title")}>
        <p className="m-0 text-ink-2">{t("mcp.consent.invalid")}</p>
      </AuthCard>
    );
  }
  const { request } = checked;
  const settings = await deps.store.settings();
  return (
    <AuthCard title={t("mcp.consent.title")} lead={t("mcp.consent.lead", { client: request.client.name, org: o.org.name })}>
      <p className="m-0 text-sm text-ink-2">{t("mcp.consent.as", { name: member.name, login: member.login })}</p>
      <div className="flex flex-col gap-2 rounded-xl border border-line bg-panel p-4 text-sm">
        <p className="m-0 font-semibold">{t("mcp.consent.can")}</p>
        <ul className="m-0 flex flex-col gap-1 pl-5">
          {settings.tools.map((tool) => (
            <li key={tool}>{t(`mcp.tool.${tool}`)}</li>
          ))}
        </ul>
        <p className="m-0 text-ink-2">{t("mcp.consent.levels", { level: t(`mcp.level.${settings.maxLevel}`) })}</p>
        <p className="m-0 break-all font-mono text-xs text-ink-3">{t("mcp.consent.redirect", { uri: new URL(request.redirectUri).origin })}</p>
      </div>
      <form method="post" action={AUTHORIZE_PATH} className="flex flex-wrap gap-2">
        {[...params].map(([k, v]) => (
          <input key={k} type="hidden" name={k} value={v} />
        ))}
        <Button type="submit" name="decision" value="allow" variant="primary" className="min-h-11">
          {t("mcp.consent.allow")}
        </Button>
        <Button type="submit" name="decision" value="deny" variant="ghost" className="min-h-11">
          {t("mcp.consent.deny")}
        </Button>
      </form>
    </AuthCard>
  );
}
