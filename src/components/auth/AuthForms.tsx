"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { useT } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";

// The sign-in screens of an organization's subdomain, over its Better Auth routes (/api/auth/...): email and password
// with the second step of TOTP or a backup code, the forgotten password and its reset link. Nobody signs up here:
// people come by invitation or through their company's SSO.

const MIN_PASSWORD = 10;
const input = "min-h-11 w-full rounded-[10px] border border-line-2 bg-field px-3 text-sm text-ink";
const fieldLabel = "flex flex-col gap-1.5 text-sm font-semibold text-ink-2";

function errorKey(e: unknown): MessageKey {
  if (!(e instanceof ApiError)) return "auth.error.generic";
  if (e.status === 429 || e.body.code === "ACCOUNT_LOCKED") return "auth.error.tooMany";
  if (e.status === 403 && e.body.code === "EMAIL_NOT_VERIFIED") return "auth.error.unverified";
  if (e.status === 403 && e.body.code === "SSO_REQUIRED") return "auth.error.ssoRequired";
  if (e.status === 401) return "auth.error.invalid";
  return "auth.error.generic";
}

export function AuthCard({ title, lead, children }: { title: string; lead?: string; children: ReactNode }) {
  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <div className="flex w-full max-w-md flex-col gap-5">
        <span aria-hidden className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-signal text-sm font-bold text-on-signal">
          CW
        </span>
        <h1 className="m-0 font-serif text-3xl font-medium leading-tight">{title}</h1>
        {lead && <p className="m-0 text-ink-2">{lead}</p>}
        {children}
      </div>
    </main>
  );
}

function Alert({ k }: { k: MessageKey | null }) {
  const t = useT();
  return k ? (
    <p role="alert" className="m-0 text-sm text-bad">
      {t(k)}
    </p>
  ) : null;
}

/** What an SSO sign-in that came back to /sign-in?error=<code> says. */
export function ssoErrorKey(code: string | undefined): MessageKey | null {
  if (!code) return null;
  if (code === "SSO_REQUIRED") return "auth.error.ssoRequired";
  if (code === "SSO_OFF") return "auth.error.ssoOff";
  if (code === "ACCOUNT_DEACTIVATED") return "auth.error.deactivated";
  return "auth.error.sso";
}

/** Email and password, then a TOTP or backup code when the account has two-step verification; the company's SSO when
 * the organization has a connection turned on. */
export function SignInForm({ sso, initialError = null }: { sso: boolean; initialError?: MessageKey | null }) {
  const t = useT();
  const [step, setStep] = useState<"password" | "totp" | "backup">("password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(initialError);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (step === "password") {
        const r = await api<{ twoFactorRedirect?: boolean }>("/api/auth/sign-in/email", { method: "POST", body: { email, password } });
        if (r.twoFactorRedirect) {
          setStep("totp");
          return;
        }
      } else {
        await api(step === "totp" ? "/api/auth/two-factor/verify-totp" : "/api/auth/two-factor/verify-backup-code", { method: "POST", body: { code: code.trim() } });
      }
      window.location.assign("/");
    } catch (err) {
      setError(step === "password" ? errorKey(err) : err instanceof ApiError && err.status === 429 ? "auth.error.tooMany" : "auth.mfa.invalid");
    } finally {
      setBusy(false);
    }
  }

  if (step !== "password") {
    return (
      <form onSubmit={submit} className="flex flex-col gap-4">
        <h2 className="m-0 text-lg font-semibold">{t("auth.mfa.title")}</h2>
        <label className={fieldLabel}>
          {t(step === "totp" ? "auth.mfa.code" : "auth.mfa.backupCode")}
          <input
            className={input}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoComplete="one-time-code"
            inputMode={step === "totp" ? "numeric" : "text"}
            required
            autoFocus
          />
        </label>
        <Alert k={error} />
        <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
          {t("auth.mfa.submit")}
        </Button>
        <Button
          variant="quiet"
          onClick={() => {
            setStep(step === "totp" ? "backup" : "totp");
            setCode("");
            setError(null);
          }}
        >
          {t(step === "totp" ? "auth.mfa.useBackup" : "auth.mfa.useTotp")}
        </Button>
      </form>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <form onSubmit={submit} className="flex flex-col gap-4">
        <label className={fieldLabel}>
          {t("auth.email")}
          <input className={input} type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
        </label>
        <label className={fieldLabel}>
          {t("auth.password")}
          <input className={input} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        <Alert k={error} />
        <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
          {t("auth.signIn.submit")}
        </Button>
        <a href="/forgot-password" className="text-sm">
          {t("auth.forgot.link")}
        </a>
      </form>
      {sso && (
        <>
          <p className="m-0 text-center text-xs uppercase text-ink-3">{t("auth.signIn.or")}</p>
          {/* eslint-disable-next-line @next/next/no-html-link-for-pages -- a route handler that redirects to the IdP, not a page */}
          <a href="/api/auth/login" className="inline-flex min-h-11 items-center justify-center rounded-[10px] border border-line-2 px-4 text-sm font-semibold text-ink no-underline">
            {t("signin.action")}
          </a>
        </>
      )}
    </div>
  );
}

/** An invitation's page: a name and a password make the account, then sign it in; when the organization requires
 * SSO, the company sign-in instead (the invited address finds the member the invitation holds). */
export function InviteAcceptForm({ token, name: invitedName, sso }: { token: string; name: string; sso: string | null }) {
  const t = useT();
  const [name, setName] = useState(invitedName);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  if (sso) {
    return (
      <div className="flex flex-col gap-4">
        <p className="m-0 text-ink-2">{sso}</p>
        {/* eslint-disable-next-line @next/next/no-html-link-for-pages -- a route handler that redirects to the IdP, not a page */}
        <a href="/api/auth/login" className="inline-flex min-h-11 items-center justify-center rounded-[10px] border border-line-2 px-4 text-sm font-semibold text-ink no-underline">
          {t("invite.ssoAction")}
        </a>
      </div>
    );
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ signIn?: boolean; twoFactor?: boolean }>("/api/invites/accept", { method: "POST", body: { token, name, password } });
      window.location.assign(r.signIn || r.twoFactor ? "/sign-in" : "/");
    } catch (err) {
      setError(err instanceof ApiError && err.status === 404 ? "invite.invalid" : err instanceof ApiError && err.status === 409 ? "auth.error.ssoRequired" : "auth.error.generic");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <label className={fieldLabel}>
        {t("invite.name")}
        <input className={input} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} />
      </label>
      <label className={fieldLabel}>
        {t("invite.password")}
        <input
          className={input}
          type="password"
          value={password}
          minLength={MIN_PASSWORD}
          maxLength={128}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          required
        />
      </label>
      <Alert k={error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
        {t("invite.submit")}
      </Button>
    </form>
  );
}

/** Asks for a reset link. The answer is the same whether the address has an account or not. */
export function ForgotForm() {
  const t = useT();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api("/api/auth/request-password-reset", { method: "POST", body: { email, redirectTo: "/reset-password" } });
      setSent(true);
    } catch (err) {
      setError(errorKey(err));
    }
  }
  return sent ? (
    <p role="status" className="m-0 text-ink-2">
      {t("auth.forgot.sent")}
    </p>
  ) : (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <label className={fieldLabel}>
        {t("auth.email")}
        <input className={input} type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
      </label>
      <Alert k={error} />
      <Button type="submit" variant="primary" className="min-h-11">
        {t("auth.forgot.submit")}
      </Button>
    </form>
  );
}

/** Sets a new password with the token of a reset link. */
export function ResetForm({ token }: { token: string | null }) {
  const t = useT();
  const [password, setPassword] = useState("");
  const [state, setState] = useState<"form" | "done">("form");
  const [error, setError] = useState<MessageKey | null>(token ? null : "auth.reset.invalid");
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!token) return;
    setError(null);
    try {
      await api("/api/auth/reset-password", { method: "POST", body: { newPassword: password, token } });
      setState("done");
    } catch (err) {
      setError(err instanceof ApiError && err.status === 400 ? "auth.reset.invalid" : errorKey(err));
    }
  }
  if (state === "done") {
    return (
      <p role="status" className="m-0 text-ink-2">
        {t("auth.reset.done")}
      </p>
    );
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <label className={fieldLabel}>
        {t("auth.reset.password")}
        <input
          className={input}
          type="password"
          value={password}
          minLength={MIN_PASSWORD}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          required
          disabled={!token}
        />
        <span className="text-xs font-normal text-ink-3">{t("auth.password.rule", { min: MIN_PASSWORD })}</span>
      </label>
      <Alert k={error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={!token}>
        {t("auth.reset.submit")}
      </Button>
    </form>
  );
}

/** The person's own security: their password, and their TOTP with its backup codes. */
export function SecurityPanel({ hasPassword, twoFactor, required }: { hasPassword: boolean; twoFactor: boolean; required: boolean }) {
  const t = useT();
  const [on, setOn] = useState(twoFactor);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [pwMsg, setPwMsg] = useState<MessageKey | null>(null);
  const [confirm, setConfirm] = useState("");
  const [setup, setSetup] = useState<{ key: string; uri: string; backupCodes: string[] } | null>(null);
  const [code, setCode] = useState("");
  const [mfaMsg, setMfaMsg] = useState<MessageKey | null>(null);

  if (!hasPassword) {
    return <p className="m-0 max-w-prose text-ink-2">{t("security.sso")}</p>;
  }

  async function changePassword(e: FormEvent) {
    e.preventDefault();
    setPwMsg(null);
    try {
      await api("/api/auth/change-password", { method: "POST", body: { currentPassword: current, newPassword: next, revokeOtherSessions: true } });
      setCurrent("");
      setNext("");
      setPwMsg("security.password.done");
    } catch (err) {
      setPwMsg(err instanceof ApiError && err.status === 400 ? "auth.error.invalid" : errorKey(err));
    }
  }
  async function startTotp(e: FormEvent) {
    e.preventDefault();
    setMfaMsg(null);
    try {
      const r = await api<{ totpURI: string; backupCodes: string[] }>("/api/auth/two-factor/enable", { method: "POST", body: { password: confirm } });
      setSetup({ key: new URL(r.totpURI).searchParams.get("secret") ?? "", uri: r.totpURI, backupCodes: r.backupCodes });
      setConfirm("");
    } catch (err) {
      setMfaMsg(errorKey(err));
    }
  }
  async function confirmTotp(e: FormEvent) {
    e.preventDefault();
    setMfaMsg(null);
    try {
      await api("/api/auth/two-factor/verify-totp", { method: "POST", body: { code: code.trim() } });
      setOn(true);
      setSetup(null);
      setCode("");
      setMfaMsg("security.mfa.enabled");
      if (required) window.location.assign("/");
    } catch {
      setMfaMsg("auth.mfa.invalid");
    }
  }
  async function disableTotp(e: FormEvent) {
    e.preventDefault();
    setMfaMsg(null);
    try {
      await api("/api/auth/two-factor/disable", { method: "POST", body: { password: confirm } });
      setOn(false);
      setConfirm("");
    } catch (err) {
      setMfaMsg(errorKey(err));
    }
  }

  return (
    <div className="flex flex-col gap-8">
      {required && !on && (
        <p role="alert" className="m-0 rounded-xl border border-warn bg-warn-soft p-3.5 text-sm">
          {t("security.mfa.required")}
        </p>
      )}
      <section aria-labelledby="sec-mfa" className="flex max-w-md flex-col gap-3">
        <h2 id="sec-mfa" className="m-0 text-lg font-semibold">
          {t("security.mfa.title")}
        </h2>
        <p className="m-0 text-sm text-ink-2">{t(on ? "security.mfa.on" : "security.mfa.off")}</p>
        {setup ? (
          <form onSubmit={confirmTotp} className="flex flex-col gap-3">
            <p className="m-0 text-sm">{t("security.mfa.scan")}</p>
            <p className="m-0 text-sm">
              {t("security.mfa.key")}: <code className="break-all font-mono">{setup.key}</code>
            </p>
            <p className="m-0 text-sm">{t("security.mfa.backupCodes")}</p>
            <ul className="m-0 grid grid-cols-2 gap-1 p-0 font-mono text-sm" style={{ listStyle: "none" }}>
              {setup.backupCodes.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
            <label className={fieldLabel}>
              {t("auth.mfa.code")}
              <input className={input} value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" required />
            </label>
            <Button type="submit" variant="primary" className="min-h-11">
              {t("security.mfa.confirm")}
            </Button>
          </form>
        ) : (
          <form onSubmit={on ? disableTotp : startTotp} className="flex flex-col gap-3">
            <label className={fieldLabel}>
              {t("security.mfa.confirmPassword")}
              <input className={input} type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="current-password" required />
            </label>
            <Button type="submit" variant={on ? "danger" : "primary"} className="min-h-11" disabled={on && required}>
              {t(on ? "security.mfa.disable" : "security.mfa.enable")}
            </Button>
          </form>
        )}
        {mfaMsg && (
          <p role={mfaMsg === "security.mfa.enabled" ? "status" : "alert"} className="m-0 text-sm">
            {t(mfaMsg)}
          </p>
        )}
      </section>
      <section aria-labelledby="sec-password" className="flex max-w-md flex-col gap-3">
        <h2 id="sec-password" className="m-0 text-lg font-semibold">
          {t("security.password.title")}
        </h2>
        <form onSubmit={changePassword} className="flex flex-col gap-3">
          <label className={fieldLabel}>
            {t("security.password.current")}
            <input className={input} type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required />
          </label>
          <label className={fieldLabel}>
            {t("security.password.new")}
            <input className={input} type="password" value={next} minLength={MIN_PASSWORD} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required />
            <span className="text-xs font-normal text-ink-3">{t("auth.password.rule", { min: MIN_PASSWORD })}</span>
          </label>
          <Button type="submit" variant="primary" className="min-h-11">
            {t("security.password.submit")}
          </Button>
          {pwMsg && (
            <p role={pwMsg === "security.password.done" ? "status" : "alert"} className="m-0 text-sm">
              {t(pwMsg)}
            </p>
          )}
        </form>
      </section>
    </div>
  );
}

/** The organization's "MFA required" switch, on the Access screen. */
export function MfaPolicySwitch() {
  const t = useT();
  const [on, setOn] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<{ required: boolean }>("/api/access/mfa")
      .then((r) => setOn(r.required))
      .catch((e: Error) => setError(e.message));
  }, []);
  async function flip(next: boolean) {
    setError("");
    try {
      const r = await api<{ required: boolean }>("/api/access/mfa", { method: "PUT", body: { required: next } });
      setOn(r.required);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <div className="flex flex-col gap-1">
      <label className="inline-flex items-center gap-2 text-sm font-semibold text-ink-2" title={t("access.mfa.hint")}>
        <input type="checkbox" role="switch" className="h-4 w-4" checked={on ?? false} disabled={on === null} onChange={(e) => void flip(e.target.checked)} />
        {t("access.mfa.title")}
      </label>
      {error && (
        <p role="alert" className="m-0 text-xs text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
