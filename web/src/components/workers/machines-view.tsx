"use client";

import { HardDrive, Layers, MemoryStick, Server, WifiOff } from "lucide-react";
import { usePathname, useSearchParams } from "next/navigation";
import { useFormatter, useTranslations } from "next-intl";

import { DataCard, DataToolbar } from "@/components/data/data-card";
import { FacetGroup, type FacetOption } from "@/components/data/facet-group";
import { ToolbarFilters } from "@/components/data/filter-sheet";
import { MetricStrip } from "@/components/data/metric-strip";
import { SearchField } from "@/components/data/search-field";
import { Segmented } from "@/components/data/segmented";
import { type ActiveFilter, NoResults } from "@/components/states/states";
import { MACHINE_LOOKS } from "@/components/status/machine-status";
import {
  countMachineFacets,
  inMachineFacet,
  MACHINE_FACETS,
  type MachineFacet,
  type MachineMetrics,
  machineMetrics,
  matchesMachine,
  needItems,
  type PageView,
  readMachineFacet,
  readView,
  workersByMachine,
} from "@/lib/machines";

import { NeedsYou } from "./machine-needs";
import { MachinesTable } from "./machines-table";
import type { Machines, Worker } from "./queries";

/** The page's query string for `view`, keeping the search: Machines takes `state`, Workers takes `status`. */
function viewSearch(view: PageView, params: URLSearchParams, change: Record<string, string | null> = {}): string {
  const next = new URLSearchParams();
  const q = "q" in change ? change.q : params.get("q");
  if (view === "workers") next.set("view", "workers");
  const facet = view === "workers" ? "status" : "state";
  const value = facet in change ? change[facet] : params.get(facet);
  if (value) next.set(facet, value);
  if (q) next.set("q", q);
  const text = next.toString();
  return text ? `?${text}` : "";
}

/** The page's view and a way to change it, kept in the URL as `?view=` (Next.js syncs useSearchParams with it). */
export function usePageView(): [PageView, (view: PageView) => void] {
  const params = useSearchParams();
  const pathname = usePathname();
  const set = (view: PageView) => {
    const current = new URLSearchParams(params.toString());
    window.history.replaceState(null, "", `${pathname}${viewSearch(view, current, { status: null, state: null })}`);
  };
  return [readView(params), set];
}

/** Machines | Workers, at the start of either view's toolbar; a row of its own under 768 px. */
export function ViewSwitch() {
  const t = useTranslations("workers.machines.view");
  const [view, setView] = usePageView();
  return (
    <Segmented
      label={t("label")}
      className="max-md:grid max-md:w-full max-md:grid-cols-2 max-md:[&>button]:justify-center"
      value={view}
      onChange={setView}
      options={[
        { value: "machines", label: t("machines"), testId: "view-machines" },
        { value: "workers", label: t("workers"), testId: "view-workers" },
      ]}
    />
  );
}

function MachineSummary({ metrics }: { metrics: MachineMetrics }) {
  const t = useTranslations("workers.machines.metrics");
  const format = useFormatter();
  const gb = (value: number) => format.number(value, { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const offlineAt = metrics.longestOffline?.last_heartbeat_at ?? null;
  const time = () => (offlineAt ? <time dateTime={offlineAt}>{format.dateTime(new Date(offlineAt), { dateStyle: "medium" })}</time> : null);
  const names = metrics.busy.map((machine) => machine.hostname);
  const disk = metrics.lowestDisk;
  const memory = metrics.mostMemory;
  const stall = memory?.machine.memory?.stall_pct;
  return (
    <MetricStrip
      label={t("label")}
      testId="machines-summary"
      metrics={[
        {
          id: "online",
          label: t("online"),
          icon: Server,
          value: metrics.online,
          display: `${metrics.online} / ${metrics.total}`,
          meta:
            metrics.offline === 0
              ? t("allOnline")
              : offlineAt
                ? t.rich("offlineMeta", { count: metrics.offline, time })
                : t("offlineNever", { count: metrics.offline }),
        },
        {
          id: "slots",
          label: t("slots"),
          icon: Layers,
          live: true,
          tone: "running",
          value: metrics.held,
          display: `${metrics.held} / ${metrics.slots}`,
          meta: names.length > 0 ? t("slotsOn", { names: format.list(names.slice(0, 3)) }) : t("slotsNone"),
        },
        {
          id: "disk",
          label: t("disk"),
          icon: HardDrive,
          value: disk ? Math.max(disk.meter.freeGb, 0.1) : 0,
          display: disk ? `${gb(disk.meter.freeGb)} GB` : "-",
          tone: disk?.meter.look === "warning" ? "attention" : undefined,
          meta: !disk
            ? t("none")
            : disk.meter.reserveGb !== null
              ? t("diskMeta", { name: disk.machine.hostname, reserve: format.number(disk.meter.reserveGb, { maximumFractionDigits: 0 }) })
              : t("diskName", { name: disk.machine.hostname }),
        },
        {
          id: "memory",
          label: t("memory"),
          icon: MemoryStick,
          value: memory ? Math.round(memory.meter.pct) : 0,
          display: memory ? `${Math.round(memory.meter.pct)}%` : "-",
          tone: memory?.meter.look === "warning" ? "attention" : undefined,
          meta: !memory
            ? t("none")
            : typeof stall === "number" && stall > 0
              ? t("memoryStall", { name: memory.machine.hostname, stall: Math.round(stall) })
              : t("memoryCalm", { name: memory.machine.hostname }),
        },
      ]}
    />
  );
}

const FACET_ICONS = { needs_you: MACHINE_LOOKS.disk_low_soon.icon, busy: MACHINE_LOOKS.busy.icon, offline: WifiOff } as const;

/**
 * The Machines view (web/DESIGN.md, Machines view): Needs you, the fleet's four figures, then the machines with their
 * meters, searched and filtered from the URL (`?q=`, `?state=`).
 */
export function MachinesView({ data, workers }: { data: Machines; workers: Worker[] }) {
  const t = useTranslations("workers.machines");
  const tStates = useTranslations("states.noResults");
  const params = useSearchParams();
  const pathname = usePathname();
  const facet = readMachineFacet(params);
  const q = params.get("q") ?? "";
  const set = (change: Record<string, string | null>) =>
    window.history.replaceState(null, "", `${pathname}${viewSearch("machines", new URLSearchParams(params.toString()), change)}`);

  const groups = workersByMachine(workers);
  const searched = q ? data.machines.filter((machine) => matchesMachine(machine, groups.get(machine.key) ?? [], q)) : data.machines;
  const counts = countMachineFacets(searched);
  const shown = searched.filter((machine) => inMachineFacet(machine, facet));
  const shownWorkers = shown.reduce((sum, machine) => sum + machine.worker_counts.total, 0);
  const revoked = workers.filter((worker) => worker.status === "revoked").length;
  const options: FacetOption[] = [
    { value: null, label: t("facets.all"), count: searched.length },
    ...MACHINE_FACETS.map((value) => ({ value, label: t(`facets.${value}`), icon: FACET_ICONS[value], count: counts[value] })),
  ];
  const inUse: ActiveFilter[] = [
    ...(facet ? [{ label: t("facets.label"), value: t(`facets.${facet}`) }] : []),
    ...(q ? [{ label: tStates("search"), value: q }] : []),
  ];
  const count = (
    <>
      {t("listSummary", { machines: shown.length, workers: shownWorkers })}
      {revoked > 0 ? <> {t("revokedHidden", { count: revoked })}</> : null}
    </>
  );

  return (
    <div className="flex flex-col gap-6">
      <NeedsYou items={needItems(data, workers)} groups={groups} />
      {data.machines.length > 0 ? <MachineSummary metrics={machineMetrics(data.machines)} /> : null}
      <section aria-labelledby="machines-title" className="flex flex-col gap-4">
        <h2 id="machines-title" className="sr-only">
          {t("title")}
        </h2>
        <DataCard
          toolbar={
            <DataToolbar label={t("caption")} count={count} countTestId="machines-list-summary">
              <ViewSwitch />
              <SearchField
                value={q}
                onCommit={(next) => set({ q: next || null })}
                label={t("search.label")}
                placeholder={t("search.placeholder")}
                clearLabel={t("search.clear")}
                debounce={150}
                maxLength={100}
                className="sm:w-64 max-md:flex-1"
                testId="machines-search"
              />
              <ToolbarFilters active={facet ? 1 : 0} summary={count} onClear={() => set({ state: null })} testId="machines-filters">
                <FacetGroup
                  label={t("facets.label")}
                  options={options}
                  selected={facet}
                  onSelect={(value) => set({ state: (value as MachineFacet | null) ?? null })}
                  countLabel={(n) => t("countLabel", { count: n })}
                  testId="machines-facets"
                />
              </ToolbarFilters>
            </DataToolbar>
          }
        >
          {shown.length === 0 ? (
            <NoResults title={t("noResults")} filters={inUse} onClear={() => set({ state: null, q: null })} />
          ) : (
            <MachinesTable machines={shown} groups={groups} />
          )}
        </DataCard>
      </section>
    </div>
  );
}
