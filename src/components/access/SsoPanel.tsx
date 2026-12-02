"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { useT } from "@/components/ui/PrefsProvider";
import type { ConnectionId, ConnectionView } from "@/lib/auth/sso-connections";
import { field, label, when } from "./shared";

// The organization's own SSO under the Groups and SSO tab: the OIDC connection (issuer, client id, client secret) and
// the SAML one (the IdP's metadata), the URLs to register with the IdP, a test sign-in before a connection is turned
// on, and the "SSO required" rule. The client secret is sent once and never shown again.

interface SsoData {
  connections: ConnectionView[];
  sp: { oidcRedirectUri: string; samlEntityId: string; samlAcsUrl: string };
  required: boolean;
}

function Url({ name, value }: { name: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs text-ink-3">{name}</span>
      <code className="text-xs [overflow-wrap:anywhere]">{value}</code>
    </div>
  );
}

export function SsoPanel({ changed }: { changed: () => Promise<void> }) {
  const t = useT();
  const [data, setData] = useState<SsoData | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      setData(await api<SsoData>("/api/access/sso"));
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function put(change: Record<string, unknown>) {
    setError("");
    setBusy(true);
    try {
      await api("/api/access/sso", { method: "PUT", body: change });
      await Promise.all([load(), changed()]);
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function test(id: ConnectionId) {
    setError("");
    try {
      const { url } = await api<{ url: string }>("/api/access/sso/test", { method: "POST", body: { id } });
      window.location.assign(url);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  async function saveOidc(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    const secret = String(f.get("clientSecret") ?? "");
    if (await put({ oidc: { issuer: f.get("issuer"), clientId: f.get("clientId"), clientSecret: secret || null } })) {
      const secretField = form.elements.namedItem("clientSecret") as HTMLInputElement | null;
      if (secretField) secretField.value = "";
    }
  }
  async function saveSaml(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    await put({ saml: { idpMetadata: new FormData(e.currentTarget).get("idpMetadata") } });
  }

  if (!data) return error ? <p role="alert" className="m-0 text-sm text-bad">{error}</p> : null;
  const of = (id: ConnectionId) => data.connections.find((c) => c.id === id);
  const oidc = of("oidc");
  const saml = of("saml");
  const anyOn = data.connections.some((c) => c.enabled);

  const status = (c: ConnectionView | undefined, id: ConnectionId) =>
    c && (
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-xs text-ink-2">
          {c.lastTest?.ok
            ? t("acc.sso.testOk", { at: when(c.lastTest.at), who: c.lastTest.email ?? c.lastTest.subject ?? "", groups: (c.lastTest.groups ?? []).join(", ") || "-" })
            : t("acc.sso.testNone")}
        </span>
        <Button className="min-h-11" disabled={busy} onClick={() => void test(id)}>
          {t("acc.sso.test")}
        </Button>
        <label className="inline-flex items-center gap-2 text-sm font-semibold text-ink-2">
          <input
            type="checkbox"
            role="switch"
            className="h-4 w-4"
            checked={c.enabled}
            disabled={busy || (!c.enabled && !c.lastTest?.ok)}
            onChange={(e) => void put({ enable: id, on: e.target.checked })}
          />
          {t("acc.sso.on")}
        </label>
      </div>
    );

  return (
    <section aria-labelledby="acc-sso" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-[1_1_320px]">
          <h2 id="acc-sso" className="m-0 text-base font-semibold">
            {t("acc.sso.title")}
          </h2>
          <p className="mt-1 mb-0 max-w-[760px] text-[13px] leading-normal text-ink-2">{t("acc.sso.lead")}</p>
        </div>
        <label className="inline-flex items-center gap-2 text-sm font-semibold text-ink-2" title={t("acc.sso.requiredHint")}>
          <input
            type="checkbox"
            role="switch"
            className="h-4 w-4"
            checked={data.required}
            disabled={busy || (!data.required && !anyOn)}
            onChange={(e) => void put({ required: e.target.checked })}
          />
          {t("acc.sso.required")}
        </label>
      </div>
      <form onSubmit={saveOidc} aria-labelledby="acc-sso-oidc" className="flex flex-col gap-3 rounded-[14px] border border-line bg-panel p-4">
        <h3 id="acc-sso-oidc" className={label}>
          {t("acc.sso.oidc")}
        </h3>
        <Url name={t("acc.sso.redirectUri")} value={data.sp.oidcRedirectUri} />
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="flex flex-col gap-1 text-sm text-ink-2">
            {t("acc.sso.issuer")}
            <input name="issuer" type="url" required maxLength={500} defaultValue={oidc?.issuer ?? ""} autoComplete="off" className={field} />
          </label>
          <label className="flex flex-col gap-1 text-sm text-ink-2">
            {t("acc.sso.clientId")}
            <input name="clientId" required maxLength={300} defaultValue={oidc?.clientId ?? ""} autoComplete="off" className={field} />
          </label>
          <label className="flex flex-col gap-1 text-sm text-ink-2">
            {t("acc.sso.clientSecret")}
            <input name="clientSecret" type="password" required={!oidc?.hasSecret} maxLength={1000} autoComplete="new-password" className={field} />
            {oidc?.hasSecret && <span className="text-xs text-ink-3">{t("acc.sso.secretKept")}</span>}
          </label>
        </div>
        <div>
          <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
            {t("acc.sso.save")}
          </Button>
        </div>
        {status(oidc, "oidc")}
      </form>
      <form onSubmit={saveSaml} aria-labelledby="acc-sso-saml" className="flex flex-col gap-3 rounded-[14px] border border-line bg-panel p-4">
        <h3 id="acc-sso-saml" className={label}>
          {t("acc.sso.saml")}
        </h3>
        <div className="grid gap-3 sm:grid-cols-2">
          <Url name={t("acc.sso.entityId")} value={data.sp.samlEntityId} />
          <Url name={t("acc.sso.acsUrl")} value={data.sp.samlAcsUrl} />
        </div>
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.sso.metadata")}
          <textarea name="idpMetadata" required rows={6} maxLength={100_000} defaultValue={saml?.idpMetadata ?? ""} className={`${field} py-2 font-mono text-xs`} />
        </label>
        <div>
          <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
            {t("acc.sso.save")}
          </Button>
        </div>
        {status(saml, "saml")}
      </form>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
    </section>
  );
}
