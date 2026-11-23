// The two-level navigation of the shell: a group of the work, then its pages. Data, so a page is one line to add.

export const CREATE_STEPS = [
  { key: "context", label: "Context" },
  { key: "research", label: "Research" },
  { key: "engage", label: "Engage" },
  { key: "angle", label: "Angle" },
  { key: "translate", label: "Translate" },
  { key: "execute", label: "Execute" },
] as const;

export const NAV = [
  { group: "Create", items: CREATE_STEPS.map((s) => ({ href: `/create/${s.key}`, label: s.label })) },
  {
    group: "Library",
    items: [
      { href: "/assets", label: "Assets" },
      { href: "/brand-brain", label: "Brand brain" },
      { href: "/prompts", label: "P.O.P prompts" },
    ],
  },
  { group: "Review", items: [{ href: "/review", label: "Approvals" }] },
] as const;

/** Under this width the sidebar starts collapsed; Cmd+B (Ctrl+B) still toggles it. */
export const NARROW_PX = 900;
