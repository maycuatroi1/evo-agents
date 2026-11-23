// The two-level navigation of the shell: a group of the work, then its pages. Data, so a page is one line to add.

export const NAV = [
  { group: "Create", items: [{ href: "/create", label: "Campaigns" }] },
  {
    group: "Library",
    items: [
      { href: "/assets", label: "Assets" },
      { href: "/brand-brain", label: "Brand brain" },
      { href: "/prompts", label: "P.O.P prompts" },
    ],
  },
  {
    group: "Review",
    items: [
      { href: "/review", label: "Approvals" },
      { href: "/curator", label: "Curator" },
    ],
  },
  { group: "Insights", items: [{ href: "/dashboard", label: "Executive dashboard" }] },
] as const;

/** Under this width the sidebar starts collapsed; Cmd+B (Ctrl+B) still toggles it. */
export const NARROW_PX = 900;
