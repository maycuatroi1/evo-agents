import type { MessageKey } from "@/lib/i18n";

// Not in the client module of the sign-in forms: the sign-in page, a server component, calls it.

/** What an SSO sign-in that came back to /sign-in?error=<code> says. */
export function ssoErrorKey(code: string | undefined): MessageKey | null {
  if (!code) return null;
  if (code === "SSO_REQUIRED") return "auth.error.ssoRequired";
  if (code === "SSO_OFF") return "auth.error.ssoOff";
  if (code === "ACCOUNT_DEACTIVATED") return "auth.error.deactivated";
  return "auth.error.sso";
}
