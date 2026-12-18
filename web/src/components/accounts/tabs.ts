export const CREDENTIAL_TABS = ["overview", "models", "secrets", "pools", "sharing"] as const;
export type CredentialTab = (typeof CREDENTIAL_TABS)[number];
export const DEFAULT_TAB: CredentialTab = "overview";

const OLD_TABS: Record<string, CredentialTab> = {
  providers: "models",
  services: "secrets",
  rotation: "pools",
};

export function credentialTabOf(value: string | null | undefined): CredentialTab {
  if (!value) return DEFAULT_TAB;
  if ((CREDENTIAL_TABS as readonly string[]).includes(value)) return value as CredentialTab;
  return OLD_TABS[value] ?? DEFAULT_TAB;
}
