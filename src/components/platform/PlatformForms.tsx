"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { useT } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";

// The root domain's own screens: an organization's sign-up and the link that verifies it, and the platform console
// (its sign-in with TOTP, the list of organizations, approval and suspension).

const MIN_PASSWORD = 10;
const input = "min-h-11 w-full rounded-[10px] border border-line-2 bg-field px-3 text-sm text-ink";
const fieldLabel = "flex flex-col gap-1.5 text-sm font-semibold text-ink-2";

function Alert({ k, text }: { k?: MessageKey | null; text?: string | null }) {
  const t = useT();
  const shown = k ? t(k) : text;
  return shown ? (
    <p role="alert" className="m-0 text-sm text-bad">
      {shown}
    </p>
  ) : null;
}

function signupErrorKey(e: unknown): MessageKey {
  if (!(e instanceof ApiError)) return "signup.error.generic";
  const code = e.body.code;
  if (e.status === 429) return "signup.error.tooMany";
  if (code === "slug_taken") return "signup.error.taken";
  if (code === "slug_reserved") return "signup.error.reserved";
  if (code === "slug") return "signup.error.slug";
  if (code === "email") return "signup.error.email";
  if (code === "password") return "signup.error.password";
  if (code === "name") return "signup.error.name";
  return "signup.error.generic";
}

/** The organization's name, its slug (its subdomain), the admin's name, address and password. */
export function SignupForm({ rootDomain }: { rootDomain: string }) {
  const t = useT();
  const [f, setF] = useState({ name: "", slug: "", adminName: "", email: "", password: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  const [sent, setSent] = useState(false);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: k === "slug" ? e.target.value.toLowerCase() : e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (f.password.length < MIN_PASSWORD) return setError("signup.error.password");
    setBusy(true);
    setError(null);
    try {
      await api("/api/platform/signup", { method: "POST", body: f });
      setSent(true);
    } catch (err) {
      setError(signupErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  if (sent) return <p className="m-0 text-ink-2">{t("signup.sent", { email: f.email })}</p>;
  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <label className={fieldLabel}>
        {t("signup.name")}
        <input className={input} value={f.name} onChange={set("name")} autoComplete="organization" required minLength={2} maxLength={80} />
      </label>
      <label className={fieldLabel}>
        {t("signup.slug")}
        <input
          className={input}
          value={f.slug}
          onChange={set("slug")}
          required
          autoCapitalize="none"
          spellCheck={false}
          pattern="[a-z][a-z0-9\-]{1,35}"
          aria-describedby="signup-slug-hint"
        />
        <span id="signup-slug-hint" className="text-xs font-normal text-ink-2">
          {t("signup.slugHint", { host: `${f.slug || "acme"}.${rootDomain}` })}
        </span>
      </label>
      <label className={fieldLabel}>
        {t("signup.adminName")}
        <input className={input} value={f.adminName} onChange={set("adminName")} autoComplete="name" maxLength={80} />
      </label>
      <label className={fieldLabel}>
        {t("auth.email")}
        <input className={input} type="email" value={f.email} onChange={set("email")} autoComplete="email" required />
      </label>
      <label className={fieldLabel}>
        {t("auth.password")}
        <input className={input} type="password" value={f.password} onChange={set("password")} autoComplete="new-password" required minLength={MIN_PASSWORD} />
      </label>
      <Alert k={error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
        {t("signup.submit")}
      </Button>
    </form>
  );
}

/** The verification link's page: posts its token once, then points to the new workspace. */
export function VerifySignup({ token }: { token: string }) {
  const t = useT();
  const [state, setState] = useState<{ kind: "busy" } | { kind: "done"; url: string } | { kind: "error"; key: MessageKey }>(
    token ? { kind: "busy" } : { kind: "error", key: "signup.verify.invalid" },
  );
  const asked = useRef(false);
  useEffect(() => {
    if (!token || asked.current) return;
    asked.current = true;
    api<{ url: string }>("/api/platform/signup/verify", { method: "POST", body: { token } })
      .then((r) => setState({ kind: "done", url: r.url }))
      .catch((e) =>
        setState({ kind: "error", key: e instanceof ApiError && e.status === 410 ? "signup.verify.expired" : e instanceof ApiError && e.status === 404 ? "signup.verify.invalid" : "signup.verify.failed" }),
      );
  }, [token]);
  if (state.kind === "busy") return <p className="m-0 text-ink-2">{t("signup.verify.busy")}</p>;
  if (state.kind === "error") return <Alert k={state.key} />;
  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 text-ink-2">{t("signup.verify.done")}</p>
      <a className="font-semibold text-signal-ink underline" href={state.url}>
        {t("signup.verify.open")}
      </a>
    </div>
  );
}

/** The console's sign-in: address, password and the authenticator's code. */
export function PlatformSignIn() {
  const t = useT();
  const [f, setF] = useState({ email: "", password: "", code: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/api/platform/login", { method: "POST", body: f });
      window.location.reload();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 429 ? "auth.error.tooMany" : err instanceof ApiError && err.status === 401 ? "platform.signIn.invalid" : "auth.error.generic");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <label className={fieldLabel}>
        {t("auth.email")}
        <input className={input} type="email" value={f.email} onChange={set("email")} autoComplete="username" required />
      </label>
      <label className={fieldLabel}>
        {t("auth.password")}
        <input className={input} type="password" value={f.password} onChange={set("password")} autoComplete="current-password" required />
      </label>
      <label className={fieldLabel}>
        {t("auth.mfa.code")}
        <input className={input} value={f.code} onChange={set("code")} autoComplete="one-time-code" inputMode="numeric" required pattern="[0-9 ]{6,7}" />
      </label>
      <Alert k={error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
        {t("platform.signIn.submit")}
      </Button>
    </form>
  );
}

export interface ConsoleOrg {
  slug: string;
  name: string;
  status: "pending_verification" | "pending_approval" | "active" | "suspended";
  createdAt: string;
  platformKeysOn: boolean;
  platformCapUsd: number;
}

export interface ConsoleKey {
  provider: string;
  name: string;
  secret: string;
  present: boolean;
  approvedBy: string | null;
}

const STATUS_KEY: Record<ConsoleOrg["status"], MessageKey> = {
  pending_verification: "platform.status.pendingVerification",
  pending_approval: "platform.status.pendingApproval",
  active: "platform.status.active",
  suspended: "platform.status.suspended",
};

/** The organizations, newest first, with what the platform admin may do to each. */
export function PlatformConsole({ email, orgs: initial, defaultBudget, keys }: { email: string; orgs: ConsoleOrg[]; defaultBudget: number; keys: ConsoleKey[] }) {
  const t = useT();
  const [orgs, setOrgs] = useState(initial);
  const [budget, setBudget] = useState<Record<string, string>>({});
  const [cap, setCap] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    setOrgs((await api<{ orgs: ConsoleOrg[] }>("/api/platform/orgs")).orgs);
  }
  async function act(slug: string, what: "approve" | "suspend") {
    if (what === "suspend" && !window.confirm(t("platform.suspend.confirm", { slug }))) return;
    setBusy(slug);
    setError(null);
    try {
      const body = what === "approve" ? { budgetUsd: Number(budget[slug] ?? defaultBudget) } : {};
      await api(`/api/platform/orgs/${encodeURIComponent(slug)}/${what}`, { method: "POST", body });
    } catch (e) {
      setError(`${slug}: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(null);
      await refresh().catch(() => undefined);
    }
  }
  async function platformKeys(slug: string, change: { on?: boolean; capUsd?: number }) {
    setBusy(slug);
    setError(null);
    try {
      await api(`/api/platform/orgs/${encodeURIComponent(slug)}/platform-keys`, { method: "PATCH", body: change });
    } catch (e) {
      setError(`${slug}: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(null);
      await refresh().catch(() => undefined);
    }
  }
  async function signOut() {
    await api("/api/platform/logout", { method: "POST", body: {} }).catch(() => undefined);
    window.location.reload();
  }

  return (
    <div className="flex w-full flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <p className="m-0 text-sm text-ink-2">{t("platform.signedInAs", { email })}</p>
        <Button variant="quiet" onClick={signOut}>
          {t("frame.signOut")}
        </Button>
      </div>
      <Alert text={error} />
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="text-left text-ink-2">
            <th className="py-2 pr-3">{t("platform.col.org")}</th>
            <th className="py-2 pr-3">{t("platform.col.status")}</th>
            <th className="py-2 pr-3">{t("platform.col.budget")}</th>
            <th className="py-2 pr-3">{t("platform.col.keys")}</th>
            <th className="py-2">{t("platform.col.actions")}</th>
          </tr>
        </thead>
        <tbody>
          {orgs.map((o) => (
            <tr key={o.slug} className="border-t border-line">
              <td className="py-2 pr-3">
                <div className="font-semibold">{o.name}</div>
                <div className="text-ink-2">{o.slug}</div>
              </td>
              <td className="py-2 pr-3">{t(STATUS_KEY[o.status])}</td>
              <td className="py-2 pr-3">
                {o.status === "pending_approval" ? (
                  <label className="flex items-center gap-1">
                    <span className="sr-only">{t("platform.budget.label", { slug: o.slug })}</span>
                    <input
                      className="min-h-9 w-24 rounded-[8px] border border-line-2 bg-field px-2"
                      type="number"
                      min={1}
                      step={1}
                      value={budget[o.slug] ?? String(defaultBudget)}
                      onChange={(e) => setBudget({ ...budget, [o.slug]: e.target.value })}
                    />
                    <span className="text-ink-2">{t("platform.budget.unit")}</span>
                  </label>
                ) : null}
              </td>
              <td className="py-2 pr-3">
                <div className="flex flex-col gap-1">
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={o.platformKeysOn} disabled={busy === o.slug} onChange={(e) => platformKeys(o.slug, { on: e.target.checked })} />
                    <span>{t("platform.keys.on")}</span>
                  </label>
                  <form
                    className="flex items-center gap-1"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void platformKeys(o.slug, { capUsd: Number(cap[o.slug] ?? o.platformCapUsd) });
                    }}
                  >
                    <span className="sr-only">{t("platform.keys.cap", { slug: o.slug })}</span>
                    <input
                      className="min-h-9 w-20 rounded-[8px] border border-line-2 bg-field px-2"
                      type="number"
                      min={0}
                      step={1}
                      aria-label={t("platform.keys.cap", { slug: o.slug })}
                      value={cap[o.slug] ?? String(o.platformCapUsd)}
                      onChange={(e) => setCap({ ...cap, [o.slug]: e.target.value })}
                    />
                    <span className="text-ink-2">{t("platform.budget.unit")}</span>
                    {cap[o.slug] !== undefined && Number(cap[o.slug]) !== o.platformCapUsd ? (
                      <Button type="submit" variant="quiet" disabled={busy === o.slug}>
                        {t("platform.keys.save")}
                      </Button>
                    ) : null}
                  </form>
                </div>
              </td>
              <td className="py-2">
                <div className="flex gap-2">
                  {o.status === "pending_approval" ? (
                    <Button variant="primary" disabled={busy === o.slug} onClick={() => act(o.slug, "approve")}>
                      {t("platform.approve")}
                    </Button>
                  ) : null}
                  {o.status === "pending_approval" || o.status === "active" ? (
                    <Button variant="danger" disabled={busy === o.slug} onClick={() => act(o.slug, "suspend")}>
                      {t("platform.suspend")}
                    </Button>
                  ) : null}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {orgs.length === 0 ? <p className="m-0 text-ink-2">{t("platform.empty")}</p> : null}
      <section aria-labelledby="platform-keys" className="flex flex-col gap-2">
        <h2 id="platform-keys" className="m-0 text-base font-semibold">
          {t("platform.keys.title")}
        </h2>
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm">
          {keys.map((k) => (
            <li key={k.provider}>
              <span className="font-semibold">{k.name}</span>{" "}
              <span className="text-ink-2">{k.present ? t("platform.keys.present", { by: k.approvedBy ?? "" }) : t("platform.keys.none", { secret: k.secret })}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
