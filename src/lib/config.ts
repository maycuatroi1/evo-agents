// The platform's configuration: the environment of the app, read once per process. Secrets are named here and never
// logged. What differs between organizations (database, bucket and its key, hub app and its secret, webhook secret, hub
// project) is not here: it is the organization's record in the control plane (src/lib/tenant/directory.ts), read per
// request, its secrets sealed under the organization's key.

export interface Config {
  hubUrl: string;
  /** The root domain (WORKSPACE_ROOT_DOMAIN, without a port): <org>.<root> is an organization's workspace, the root
   * itself serves sign-up, the organization-name entry and the platform console. */
  rootDomain: string;
  /** The control plane's database (CONTROL_DATABASE_URL): the directory of organizations, never their data. */
  controlDatabaseUrl: string;
  sessionKey: string;
  /** "oidc": people sign in with a password or through the organization's own SSO connections (OIDC or SAML, set on
   * its Access screen); "dev": the local stand-in, development and test only. */
  sso: "oidc" | "dev";
  /** The local dev stand-in's person (WORKSPACE_SSO=dev only): DEV_SSO_NAME, and DEV_SSO_ADMIN=1 to open the admin
   * screens in this app, DEV_SSO_GROUPS (comma-separated) for the IdP groups its sign-in carries. It never makes
   * anyone an admin on the hub. */
  devUser: { name?: string; admin: boolean; groups: string[] };
  /** The single-organization deployment's OIDC provider (OIDC_*), optional: no sign-in uses it any longer, it is only
   * what the legacy import turns into that organization's own SSO connection. Empty when not set. */
  oidc: { issuer: string; clientId: string; clientSecret: string; redirectUri: string };
  /** The bucket service and the platform's keys on it, which provisioning uses to make an organization's bucket and
   * its access key (src/lib/tenant/minio.ts); each organization's media is reached with its own key. */
  s3: S3Access;
  /** The render service, when the deployment runs one: its address on the internal network, the token both sides
   * sign with, and the bucket's address as the render service reaches it (presigned addresses carry their host). */
  render: { url: string; token: string; bucketEndpoint?: string } | null;
  /** The workspace's ops identity on the hub (EVO_HUB_TOKEN, the token `pnpm crew:sync` and `pnpm kg:sync` use):
   * it alone creates and changes the spaces' audience chats. Unset, the app leaves them to `pnpm kg:sync`. */
  opsToken?: string;
  /** How a browser reaches an organization's subdomain: the scheme (WORKSPACE_PUBLIC_SCHEME, https in production and
   * http elsewhere) and the port when it is not the scheme's own (WORKSPACE_PUBLIC_PORT, e.g. 3000 in development).
   * Sign-in links in mail and the sign-in's own origin checks are built from them. */
  publicScheme?: "http" | "https";
  publicPort?: string;
  /** Mailgun, which sends the sign-in mail (verification, password reset): the platform's key and sending domain. */
  mail?: MailConfig;
}

export interface MailConfig {
  apiKey: string;
  domain: string;
  /** https://api.mailgun.net, or https://api.eu.mailgun.net for a domain in the EU region. */
  apiUrl: string;
  /** The From header; "<app name> <no-reply@domain>" when unset. */
  from?: string;
}

export interface S3Access {
  endpoint?: string;
  region: string;
  accessKeyId: string;
  secretAccessKey: string;
}

/** WORKSPACE_ROOT_DOMAIN as a bare lower-case host name: no scheme, port, path or trailing dot. */
export function rootDomainOf(raw: string): string {
  const host = raw.trim().toLowerCase().replace(/^[a-z]+:\/\//, "").replace(/[/:].*$/, "").replace(/\.$/, "");
  if (!/^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$/.test(host)) throw new Error("WORKSPACE_ROOT_DOMAIN is not a host name");
  return host;
}

function need(env: Record<string, string | undefined>, name: string): string {
  const value = env[name];
  if (!value) throw new Error(`missing environment variable ${name}`);
  return value;
}

export function loadConfig(env: Record<string, string | undefined> = process.env): Config {
  const sso = env.WORKSPACE_SSO === "dev" ? "dev" : "oidc";
  if (sso === "dev" && env.NODE_ENV !== "development" && env.NODE_ENV !== "test") {
    throw new Error("WORKSPACE_SSO=dev is allowed only with NODE_ENV=development or test");
  }
  const oidc = (name: string) => env[name]?.trim() ?? "";
  return {
    hubUrl: need(env, "HUB_URL").replace(/\/+$/, ""),
    rootDomain: rootDomainOf(need(env, "WORKSPACE_ROOT_DOMAIN")),
    controlDatabaseUrl: need(env, "CONTROL_DATABASE_URL"),
    sessionKey: need(env, "SESSION_KEY"),
    sso,
    devUser:
      sso === "dev"
        ? { name: env.DEV_SSO_NAME?.trim() || undefined, admin: env.DEV_SSO_ADMIN === "1", groups: (env.DEV_SSO_GROUPS ?? "").split(",").map((g) => g.trim()).filter(Boolean) }
        : { admin: false, groups: [] },
    oidc: {
      issuer: oidc("OIDC_ISSUER"),
      clientId: oidc("OIDC_CLIENT_ID"),
      clientSecret: oidc("OIDC_CLIENT_SECRET"),
      redirectUri: oidc("OIDC_REDIRECT_URI"),
    },
    s3: {
      endpoint: env.S3_ENDPOINT || undefined,
      region: env.S3_REGION ?? "auto",
      accessKeyId: need(env, "S3_ACCESS_KEY_ID"),
      secretAccessKey: need(env, "S3_SECRET_ACCESS_KEY"),
    },
    render:
      env.RENDER_URL && env.RENDER_TOKEN
        ? { url: env.RENDER_URL.replace(/\/+$/, ""), token: env.RENDER_TOKEN, bucketEndpoint: env.S3_INTERNAL_ENDPOINT || undefined }
        : null,
    opsToken: env.EVO_HUB_TOKEN || undefined,
    publicScheme: env.WORKSPACE_PUBLIC_SCHEME === "http" || env.WORKSPACE_PUBLIC_SCHEME === "https" ? env.WORKSPACE_PUBLIC_SCHEME : env.NODE_ENV === "production" ? "https" : "http",
    publicPort: /^\d{1,5}$/.test(env.WORKSPACE_PUBLIC_PORT ?? "") ? env.WORKSPACE_PUBLIC_PORT : undefined,
    mail:
      env.MAILGUN_API_KEY && env.MAILGUN_DOMAIN
        ? { apiKey: env.MAILGUN_API_KEY, domain: env.MAILGUN_DOMAIN, apiUrl: (env.MAILGUN_API_URL || "https://api.mailgun.net").replace(/\/+$/, ""), from: env.MAIL_FROM || undefined }
        : undefined,
  };
}

let cached: Config | undefined;
export function config(): Config {
  cached ??= loadConfig();
  return cached;
}
