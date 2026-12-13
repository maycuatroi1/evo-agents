"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";

import { countText, NAV_SECTIONS, type NavSection } from "./nav";
import { useProjectMenu } from "./project-menu";
import { useSelectedProject } from "./project-switcher";

const SECTIONS = Object.keys(NAV_SECTIONS) as NavSection[];

export function SectionTabs() {
  const t = useTranslations("nav");
  const pathname = usePathname();
  const project = useSelectedProject();
  const menu = useProjectMenu(project, pathname);
  const section = menu ? SECTIONS.find((id) => menu.tabs[id].some((tab) => tab.active)) : undefined;
  if (!menu || !section) return null;
  const tabs = menu.tabs[section];
  if (tabs.length < 2) return null;
  return (
    <nav
      aria-label={t(section)}
      data-testid="section-tabs"
      data-section={section}
      className="-mt-2 flex w-full items-end gap-1 overflow-x-auto shadow-[inset_0_-1px_0_var(--color-border)] md:-mt-3"
    >
      {tabs.map((tab) => (
        <Link
          key={tab.key}
          href={tab.href}
          aria-current={tab.active ? "page" : undefined}
          data-testid={`tab-${tab.testId.replace(/^nav-/, "")}`}
          className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-t-sm border-b-2 border-transparent px-3 text-sm whitespace-nowrap text-muted-foreground transition-colors outline-none hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring aria-[current=page]:border-brand aria-[current=page]:font-medium aria-[current=page]:text-foreground max-md:h-11 [&_svg]:size-4 [&_svg]:shrink-0"
        >
          {tab.icon}
          {tab.name}
          {tab.count && tab.value ? (
            <span className="rounded-full bg-running-soft px-1.5 text-[11px] leading-4.5 font-medium text-running tabular-nums">
              {countText(tab.value)}
            </span>
          ) : null}
        </Link>
      ))}
    </nav>
  );
}
