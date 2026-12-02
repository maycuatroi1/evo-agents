import { translate, type Locale, type MessageKey, type Vars } from "./i18n";
import type { MailConfig } from "./config";

// The sign-in mail (address verification, password reset, invitation), sent through Mailgun's API with the platform's key and
// sending domain. Each message carries Vietnamese and English, from the interface's catalogs: the person's language is
// not known before they sign in. Nothing here logs a link or a key: a link signs a person in.

export interface Mail {
  to: string;
  subject: string;
  text: string;
  html: string;
}

export type SendMail = (mail: Mail) => Promise<void>;

export type MailKind = "verify" | "reset" | "invite";

const KEYS: Record<MailKind, { subject: MessageKey; body: MessageKey; action: MessageKey }> = {
  verify: { subject: "mail.verify.subject", body: "mail.verify.body", action: "mail.verify.action" },
  reset: { subject: "mail.reset.subject", body: "mail.reset.body", action: "mail.reset.action" },
  invite: { subject: "mail.invite.subject", body: "mail.invite.body", action: "mail.invite.action" },
};

const escapeHtml = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** The message of `kind` to `to`, with the link `url`: Vietnamese, then English. */
export function composeMail(kind: MailKind, to: string, vars: { org: string; name: string; url: string; hours: number }): Mail {
  const k = KEYS[kind];
  const v: Vars = { org: vars.org, name: vars.name, hours: vars.hours };
  const part = (locale: Locale) => ({
    body: translate(locale, k.body, v),
    action: translate(locale, k.action, v),
    ignore: translate(locale, "mail.ignore", v),
  });
  const parts = [part("vi"), part("en")];
  const subject = `${translate("vi", k.subject, v)} / ${translate("en", k.subject, v)}`;
  const text = parts.map((p) => `${p.body}\n\n${p.action}: ${vars.url}\n\n${p.ignore}`).join("\n\n---\n\n");
  const link = escapeHtml(vars.url);
  const html = parts
    .map((p) => `<p>${escapeHtml(p.body)}</p><p><a href="${link}">${escapeHtml(p.action)}</a></p><p>${escapeHtml(p.ignore)}</p>`)
    .join("<hr>");
  return { to, subject, text, html };
}

/** Sends through Mailgun: POST <api>/v3/<domain>/messages, basic auth api:<key>. */
export function mailgun(cfg: MailConfig, appName: string, f: typeof fetch = fetch): SendMail {
  const from = cfg.from ?? `${appName} <no-reply@${cfg.domain}>`;
  const auth = `Basic ${Buffer.from(`api:${cfg.apiKey}`).toString("base64")}`;
  return async (mail) => {
    const form = new URLSearchParams({ from, to: mail.to, subject: mail.subject, text: mail.text, html: mail.html });
    const res = await f(`${cfg.apiUrl}/v3/${encodeURIComponent(cfg.domain)}/messages`, {
      method: "POST",
      headers: { Authorization: auth, "Content-Type": "application/x-www-form-urlencoded" },
      body: form,
    });
    if (!res.ok) throw new Error(`Mailgun refused the message (${res.status})`);
  };
}

/** Outside production, with no Mailgun key: the message goes to the server's log, so a developer can follow the link.
 * In production there is no stand-in. */
export function mailer(cfg: MailConfig | undefined, appName: string, env: Record<string, string | undefined> = process.env): SendMail {
  if (cfg) return mailgun(cfg, appName);
  if (env.NODE_ENV === "production") {
    return async () => {
      throw new Error("MAILGUN_API_KEY and MAILGUN_DOMAIN are not set: no sign-in mail can be sent");
    };
  }
  return async (mail) => {
    console.info(`[mail] to ${mail.to}: ${mail.subject}\n${mail.text}`);
  };
}
