"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { activeNav, navFor, type NavId } from "@/lib/design/nav";
import { useT } from "../ui/PrefsProvider";

const ICONS: Record<Exclude<NavId, "home">, ReactNode> = {
  threads: <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />,
  crew: (
    <>
      <circle cx="9" cy="7" r="4" />
      <path d="M2 21v-2a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v2" />
      <path d="M16 3.1a4 4 0 0 1 0 7.8M22 21v-2a4 4 0 0 0-3-3.9" />
    </>
  ),
  video: (
    <>
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="M7 4v16M17 4v16M2 9h5M2 15h5M17 9h5M17 15h5" />
    </>
  ),
  flow: (
    <>
      <rect x="2" y="3" width="7" height="6" rx="1.5" />
      <rect x="15" y="9" width="7" height="6" rx="1.5" />
      <rect x="2" y="15" width="7" height="6" rx="1.5" />
      <path d="M9 6h2.5a2 2 0 0 1 2 2v2.5a1.5 1.5 0 0 0 1.5 1.5M9 18h2.5a2 2 0 0 0 2-2v-2.5" />
    </>
  ),
  curator: (
    <>
      <path d="M21 12a9 9 0 1 1-2.6-6.4L21 8" />
      <path d="M21 3v5h-5" />
    </>
  ),
  graph: (
    <>
      <circle cx="6" cy="6" r="3" />
      <circle cx="18" cy="9" r="3" />
      <circle cx="9" cy="19" r="3" />
      <path d="m9 6.6 6.1 1.6M7 9l1.4 7M11.4 17.3l4.9-5.8" />
    </>
  ),
  rules: (
    <>
      <rect x="4" y="10" width="16" height="11" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3" />
    </>
  ),
  skills: (
    <>
      <path d="M12 3 4 7l8 4 8-4z" />
      <path d="m4 12 8 4 8-4M4 17l8 4 8-4" />
    </>
  ),
  pilot: (
    <>
      <path d="M3 3v18h18" />
      <path d="m7 15 4-4 3 3 5-6" />
    </>
  ),
  connectors: (
    <>
      <path d="M9 2v5M15 2v5" />
      <path d="M6 7h12v4a6 6 0 0 1-12 0z" />
      <path d="M12 17v5" />
    </>
  ),
  budgets: (
    <>
      <rect x="2" y="6" width="20" height="14" rx="2" />
      <path d="M2 10h20M6 3h12" />
      <path d="M16 15h2" />
    </>
  ),
  access: (
    <>
      <circle cx="9" cy="8" r="4" />
      <path d="M2 21v-2a4 4 0 0 1 4-4h5" />
      <rect x="15" y="15" width="7" height="6" rx="1" />
      <path d="M16.5 15v-2a2 2 0 0 1 4 0v2" />
    </>
  ),
  library: (
    <>
      <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
      <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
    </>
  ),
};

/** The vertical rail of the frame; under 768 px it lies across the top. Each item names itself on hover and focus.
 * Admin items show to admins only: Connectors to the hub's, Budgets and Access to the app's too. */
export function Rail({ admin = false, hubAdmin = false, budget = false }: { admin?: boolean; hubAdmin?: boolean; budget?: boolean }) {
  const t = useT();
  const active = activeNav(usePathname() ?? "/");
  return (
    <nav
      aria-label={t("nav.label")}
      className="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-line bg-panel px-3 py-2 md:sticky md:top-0 md:h-dvh md:w-14 md:flex-col md:overflow-visible md:border-b-0 md:border-r md:px-0 md:py-3"
    >
      <ul className="m-0 flex list-none items-center gap-1.5 p-0 md:flex-col">
        {navFor(admin, hubAdmin, { budget }).map((item) => {
          const label = t(item.labelKey);
          const current = item.id === active;
          if (item.id === "home") {
            return (
              <li key={item.id} className="group relative md:mb-2">
                <Link
                  href="/"
                  aria-label={label}
                  aria-current={current ? "page" : undefined}
                  className="flex h-[30px] w-[30px] items-center justify-center rounded-lg bg-signal text-[11px] font-bold text-on-signal no-underline hover:text-on-signal"
                >
                  CW
                </Link>
                <Tip>{label}</Tip>
              </li>
            );
          }
          const icon = (
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              {ICONS[item.id]}
            </svg>
          );
          const box = "flex h-10 w-10 items-center justify-center rounded-[10px]";
          return (
            <li key={item.id} className="group relative">
              {item.href ? (
                <Link
                  href={item.href}
                  aria-label={label}
                  aria-current={current ? "page" : undefined}
                  className={`${box} transition-colors duration-150 ${current ? "bg-signal-soft text-signal-ink" : "text-ink-2 hover:bg-hover hover:text-ink"}`}
                >
                  {icon}
                </Link>
              ) : (
                <span role="link" aria-disabled="true" aria-label={t("nav.soon", { label })} className={`${box} cursor-not-allowed text-ink-3`}>
                  {icon}
                </span>
              )}
              <Tip>{item.href ? label : t("nav.soon", { label })}</Tip>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

function Tip({ children }: { children: ReactNode }) {
  return (
    <span
      aria-hidden
      className="pointer-events-none absolute left-full top-1/2 z-20 ml-2 hidden -translate-y-1/2 whitespace-nowrap rounded-md border border-line-2 bg-panel-2 px-2 py-1 text-xs text-ink opacity-0 transition-opacity duration-150 group-focus-within:opacity-100 group-hover:opacity-100 md:block"
    >
      {children}
    </span>
  );
}
