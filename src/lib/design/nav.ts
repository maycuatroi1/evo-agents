import type { MessageKey } from "../i18n";

// The vertical navigation of the frame. A screen a later step has not built yet has no href: the rail shows it
// as coming soon instead of a link to nothing.

export type NavId = "home" | "threads" | "crew" | "video" | "curator" | "graph" | "rules" | "connectors" | "access" | "library";

export interface NavItem {
  id: NavId;
  labelKey: MessageKey;
  href: string | null;
  /** Path prefixes that belong to this item; "/" matches only the root. */
  match: readonly string[];
  /** Shown to the hub's admins only. */
  admin?: boolean;
}

export const NAV: readonly NavItem[] = [
  { id: "home", labelKey: "nav.home", href: "/", match: ["/"] },
  { id: "threads", labelKey: "nav.threads", href: "/create", match: ["/create"] },
  { id: "crew", labelKey: "nav.crew", href: "/crew", match: ["/crew"] },
  { id: "video", labelKey: "nav.video", href: "/video", match: ["/video"] },
  { id: "curator", labelKey: "nav.curator", href: "/curator", match: ["/curator"] },
  { id: "graph", labelKey: "nav.graph", href: "/graph", match: ["/graph"] },
  { id: "rules", labelKey: "nav.rules", href: "/rules", match: ["/rules"] },
  { id: "connectors", labelKey: "nav.connectors", href: "/connectors", match: ["/connectors"], admin: true },
  { id: "access", labelKey: "nav.access", href: "/access", match: ["/access"], admin: true },
  { id: "library", labelKey: "nav.library", href: "/library", match: ["/library", "/brand-brain", "/prompts", "/dashboard", "/review"] },
];

/** The pages of the Library section: the brand brain, the P.O.P prompts, the dashboard and the Assets store. */
export const LIBRARY = [
  { href: "/library/brain", titleKey: "page.brandBrain", bodyKey: "library.brandBrain" },
  { href: "/library/prompts", titleKey: "page.prompts", bodyKey: "library.prompts" },
  { href: "/library/dashboard", titleKey: "page.dashboard", bodyKey: "library.dashboard" },
  { href: "/library/assets", titleKey: "page.assets", bodyKey: "library.assets" },
] as const satisfies readonly { href: string; titleKey: MessageKey; bodyKey: MessageKey }[];

/** The rail's items for this person: the admin items only for an admin. */
export function navFor(admin: boolean): readonly NavItem[] {
  return NAV.filter((item) => admin || !item.admin);
}

export function activeNav(pathname: string): NavId | null {
  const hit = NAV.find((item) =>
    item.match.some((m) => (m === "/" ? pathname === "/" : pathname === m || pathname.startsWith(`${m}/`))),
  );
  return hit?.id ?? null;
}
