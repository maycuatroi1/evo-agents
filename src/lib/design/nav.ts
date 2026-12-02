import type { MessageKey } from "../i18n";

// The vertical navigation of the frame. A screen a later step has not built yet has no href: the rail shows it
// as coming soon instead of a link to nothing.

export type NavId = "home" | "threads" | "crew" | "video" | "flow" | "curator" | "graph" | "rules" | "skills" | "connectors" | "budgets" | "access" | "pilot" | "library";

export interface NavItem {
  id: NavId;
  labelKey: MessageKey;
  href: string | null;
  /** Path prefixes that belong to this item; "/" matches only the root. */
  match: readonly string[];
  /** Shown to admins only: "hub" to the hub's admins (the connector keys and routing), "workspace" to the app's admins
   * too (the Access screen). */
  admin?: "hub" | "workspace";
  /** Shown to whoever holds this permission of the access profiles (the Budgets screen). */
  permission?: "budget";
}

export const NAV: readonly NavItem[] = [
  { id: "home", labelKey: "nav.home", href: "/", match: ["/"] },
  { id: "threads", labelKey: "nav.threads", href: "/create", match: ["/create"] },
  { id: "crew", labelKey: "nav.crew", href: "/crew", match: ["/crew"] },
  { id: "video", labelKey: "nav.video", href: "/video", match: ["/video"] },
  { id: "flow", labelKey: "nav.flow", href: "/flow", match: ["/flow"] },
  { id: "curator", labelKey: "nav.curator", href: "/curator", match: ["/curator"] },
  { id: "graph", labelKey: "nav.graph", href: "/graph", match: ["/graph"] },
  { id: "rules", labelKey: "nav.rules", href: "/rules", match: ["/rules"] },
  { id: "skills", labelKey: "nav.skills", href: "/skills", match: ["/skills"] },
  { id: "connectors", labelKey: "nav.connectors", href: "/connectors", match: ["/connectors"], admin: "hub" },
  { id: "budgets", labelKey: "nav.budgets", href: "/budgets", match: ["/budgets"], permission: "budget" },
  { id: "access", labelKey: "nav.access", href: "/access", match: ["/access"], admin: "workspace" },
  { id: "pilot", labelKey: "nav.pilot", href: "/pilot", match: ["/pilot"], admin: "workspace" },
  { id: "library", labelKey: "nav.library", href: "/library", match: ["/library", "/brand-brain", "/prompts", "/dashboard", "/review"] },
];

/** The pages of the Library section: the brand brain, the P.O.P prompts, the dashboard, the Assets board and the Drive. */
export const LIBRARY = [
  { href: "/library/brain", titleKey: "page.brandBrain", bodyKey: "library.brandBrain" },
  { href: "/library/prompts", titleKey: "page.prompts", bodyKey: "library.prompts" },
  { href: "/library/dashboard", titleKey: "page.dashboard", bodyKey: "library.dashboard" },
  { href: "/library/assets", titleKey: "page.assets", bodyKey: "library.assets" },
  { href: "/library/drive", titleKey: "page.drive", bodyKey: "library.drive" },
] as const satisfies readonly { href: string; titleKey: MessageKey; bodyKey: MessageKey }[];

/** The rail's items for this person: the admin items only for an admin of their kind, a permission's item only for
 * who holds it. A hub admin is also an admin of the app. */
export function navFor(admin: boolean, hubAdmin = admin, holds: { budget?: boolean } = { budget: admin || hubAdmin }): readonly NavItem[] {
  return NAV.filter(
    (item) =>
      (!item.admin || (item.admin === "hub" ? hubAdmin : admin || hubAdmin)) && (!item.permission || Boolean(holds[item.permission])),
  );
}

export function activeNav(pathname: string): NavId | null {
  const hit = NAV.find((item) =>
    item.match.some((m) => (m === "/" ? pathname === "/" : pathname === m || pathname.startsWith(`${m}/`))),
  );
  return hit?.id ?? null;
}
