"use client";

import { Server } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from "@/components/ui/sidebar";
import { type FleetLook, fleetLook } from "@/lib/machines";
import { WORKERS_HREF } from "@/components/workers/queries";
import { cn } from "@/lib/utils";

import { useFleet } from "./nav-counts";

/** The dot of each look: amber when a machine needs a person, cobalt while runs go, red when none answers; none else. */
const DOT: Record<Exclude<FleetLook, "none">, string> = {
  attention: "bg-attention-solid",
  running: "bg-running",
  danger: "bg-danger-solid",
};

/**
 * The fleet line at the foot of the sidebar, from the visitor's machines (GET /v1/machines, every 30 seconds): "3
 * machines need you, 7 of 8 online" with an amber dot when a machine needs a person, otherwise "8 machines, 2 runs"
 * with a cobalt dot only while runs go. A link to the Workers page; folded, the dot (or a server icon while all is
 * calm) with the words in a tooltip. Its height is kept while the list loads.
 */
export function FleetLine({ onNavigate }: { onNavigate?: () => void }) {
  const t = useTranslations("nav.fleet");
  const state = useFleet();

  if (state.status === "loading") {
    return (
      <div
        aria-hidden="true"
        data-testid="fleet-line-loading"
        className="h-8 shrink-0 rounded-sm bg-muted max-md:h-11 group-data-[collapsible=icon]:size-8"
      />
    );
  }

  const bold = (chunks: ReactNode) => <b className="font-medium text-foreground">{chunks}</b>;
  let look: FleetLook = "none";
  let words: ReactNode = t("errorMachines");
  let tooltip: ReactNode = null;
  const fleet = state.status === "ready" ? state.fleet : null;
  if (fleet) {
    look = fleetLook(fleet);
    if (fleet.total === 0) words = t("noneYet");
    else if (fleet.online === 0) words = t.rich("noMachine", { total: fleet.total, b: bold });
    else if (fleet.needYou > 0) {
      words = t.rich("need", { count: fleet.needYou, online: fleet.online, total: fleet.total, b: bold });
      tooltip = t("tooltipNeed", { count: fleet.needYou });
    } else words = t.rich("machines", { total: fleet.total, runs: fleet.runs, b: bold });
  }

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <SidebarMenuButton
          asChild
          tooltip={{ children: tooltip ?? words }}
          className="gap-2 bg-muted text-xs leading-4 font-normal hover:bg-accent hover:text-muted-foreground group-data-[collapsible=icon]:justify-center"
        >
          <Link
            href={WORKERS_HREF}
            onClick={onNavigate}
            data-testid="fleet-line"
            data-tone={look}
            data-total={fleet?.total}
            data-online={fleet?.online}
            data-need={fleet?.needYou}
            data-runs={fleet?.runs}
          >
            {look === "none" ? (
              <Server aria-hidden="true" className="hidden size-4 shrink-0 group-data-[collapsible=icon]:block" />
            ) : (
              <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", DOT[look])} />
            )}
            <span className="min-w-0 flex-1 truncate group-data-[collapsible=icon]:sr-only">{words}</span>
          </Link>
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
