"use client";

import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown } from "lucide-react";
import { useTranslations } from "next-intl";
import { memo, type ReactNode, type RefObject, useDeferredValue, useLayoutEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import { DelegationRow } from "./agent-delegation";
import { AgentRow } from "./trace-agent-row";
import type { RunEvent } from "./queries";
import { TraceTyping } from "./chat-parts";
import { eventsOfAgent, type RunTask, runTasks, taskOf } from "./run-tasks";
import { buildTrace, openByDefault, TRACE_VIRTUAL_THRESHOLD } from "./trace-model";
import { AskRow, MoveRow, PlanRow, SystemRow, type TraceContext, UserRow } from "./trace-rows";
import { callRunning, groupByIntent, type NormalItem } from "./trace-groups";
import { GroupRow } from "./trace-tools";
import type { LogStatus } from "./use-run-log";
import { useTraceOutputs } from "./use-run-outputs";

export type { TraceContext };

export type TraceReveal = { call: string | null; seq: number | null; nonce: number };

const END_SLACK = 32;
const ITEM_ESTIMATE = 64;

const NO_TASKS: readonly RunTask[] = [];

const Item = memo(
  function Item({
    item,
    context,
    tasks,
    open,
    onToggle,
  }: {
    item: NormalItem;
    context: TraceContext;
    tasks: readonly RunTask[];
    open: string;
    onToggle: (key: string, open: boolean) => void;
    signature: string;
  }) {
    switch (item.type) {
      case "group":
        return <GroupRow group={item} open={open} onToggle={onToggle} active={context.active} />;
      case "agent":
        return <AgentRow item={item} context={context} />;
      case "delegation":
        return <DelegationRow item={item} tasks={tasks} context={context} />;
      case "plan":
        return <PlanRow item={item} />;
      case "ask":
        return <AskRow item={item} context={context} />;
      case "user":
        return <UserRow item={item} context={context} />;
      case "move":
        return <MoveRow item={item} context={context} />;
      case "system":
        return <SystemRow item={item} />;
    }
  },
  (before, after) =>
    before.signature === after.signature && before.open === after.open && before.context === after.context && before.onToggle === after.onToggle,
  // `tasks` is left out: what a delegation shows of its tasks is in its signature.
);

function signature(item: NormalItem, tasks: readonly RunTask[]): string {
  switch (item.type) {
    case "delegation":
      return item.calls
        .map(({ key, tool }) => {
          const task = taskOf(tasks, tool.id);
          return `${key}:${tool.status}:${tool.endedAt}:${task?.id}:${task?.status}:${task?.endedAt}:${task?.activity}:${task?.prompt?.length ?? -1}:${task?.result?.length ?? -1}`;
        })
        .join("|");
    case "agent":
      return `${item.key}:${item.text.length}:${item.thought?.text.length ?? -1}:${item.thought?.ms ?? -1}`;
    case "group":
      return item.calls
        .map(({ key, tool }) => `${key}:${tool.status}:${tool.title}:${tool.arg}:${tool.ms}:${tool.exitCode}:${tool.output?.length ?? -1}:${tool.diff?.added}:${tool.diff?.removed}`)
        .join("|");
    default:
      return item.key;
  }
}

type Virtual = ReturnType<typeof useVirtualizer<HTMLDivElement, HTMLLIElement>>;

const LINE = "";

function lineClass(item: NormalItem) {
  return cn(LINE, item.type === "group" ? "py-0" : null);
}

function VirtualItems({
  items,
  render,
  scrollRef,
  virtualRef,
}: {
  items: readonly NormalItem[];
  render: (item: NormalItem) => ReactNode;
  scrollRef: RefObject<HTMLDivElement | null>;
  virtualRef: RefObject<Virtual | null>;
}) {
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer<HTMLDivElement, HTMLLIElement>({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ITEM_ESTIMATE,
    getItemKey: (index) => items[index].key,
    overscan: 8,
  });
  useLayoutEffect(() => {
    virtualRef.current = virtualizer;
    return () => {
      virtualRef.current = null;
    };
  }, [virtualRef, virtualizer]);
  return (
    <ol className="relative" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((row) => {
        const item = items[row.index];
        return (
          <li
            key={row.key}
            ref={virtualizer.measureElement}
            data-index={row.index}
            className={cn("absolute inset-x-0 top-0", lineClass(item), row.index === items.length - 1 && "before:hidden")}
            style={{ transform: `translateY(${row.start}px)` }}
            data-testid="trace-item"
            data-type={item.type}
            data-seq={item.seq}
          >
            {render(item)}
          </li>
        );
      })}
    </ol>
  );
}

function revealTarget(items: readonly NormalItem[], reveal: TraceReveal) {
  for (let index = 0; index < items.length; index += 1) {
    const item = items[index];
    if (item.type === "group") {
      const call = reveal.call === null ? undefined : item.calls.find((entry) => entry.tool.id === reveal.call);
      if (call) return { index, item, call, id: null };
    } else if (item.type === "delegation") {
      if (reveal.call !== null && item.calls.some((entry) => entry.tool.id === reveal.call)) return { index, item, call: null, id: reveal.call };
    } else if (reveal.seq !== null && item.seq === reveal.seq) return { index, item, call: null, id: null };
  }
  return null;
}

export function AgentTrace({
  events,
  status,
  context,
  shown = true,
  fill = false,
  reveal = null,
  agent = null,
  tasks: given,
}: {
  events: readonly RunEvent[];
  agent?: string | null;
  tasks?: readonly RunTask[];
  status: LogStatus;
  context: TraceContext;
  shown?: boolean;
  reveal?: TraceReveal | null;
  fill?: boolean | "always";
}) {
  const t = useTranslations("runs.detail.trace");
  const tLog = useTranslations("runs.detail.log");
  const deferred = useDeferredValue(events);
  const own = useMemo(() => eventsOfAgent(deferred, agent), [deferred, agent]);
  const built = useMemo(() => buildTrace(own), [own]);
  const read = useMemo(() => (given ? null : runTasks(deferred)), [given, deferred]);
  const tasks = given ?? read ?? NO_TASKS;
  const hidden = useTraceOutputs()?.index?.hiddenSystem;
  const items = useMemo(() => {
    const grouped = groupByIntent(built);
    return hidden?.size ? grouped.filter((item) => !(item.type === "system" && hidden.has(item.seq))) : grouped;
  }, [built, hidden]);
  const rawLeft = useMemo(() => built.reduce((sum, item) => sum + (item.type === "raw" ? item.events.length : 0), 0), [built]);
  const [toggled, setToggled] = useState<ReadonlyMap<string, boolean>>(() => new Map());
  const [follow, setFollow] = useState(true);
  const scrollRef = useRef<HTMLDivElement>(null);
  const virtualRef = useRef<Virtual | null>(null);
  const lastTop = useRef(0);
  const virtual = items.length > TRACE_VIRTUAL_THRESHOLD;
  // A group whose last call runs is the trace's live element (its clock): no typing dots after it.
  const lastItem = items[items.length - 1];
  const liveGroup = lastItem?.type === "group" && callRunning(lastItem.calls[lastItem.calls.length - 1].tool);
  const typing = context.working && status !== "failed" && !liveGroup;

  const onToggle = useMemo(
    () => (key: string, open: boolean) =>
      setToggled((previous) => {
        const next = new Map(previous);
        next.set(key, open);
        return next;
      }),
    [],
  );
  const isOpen = (item: NormalItem): string =>
    item.type === "group"
      ? `${toggled.get(item.key) ? 1 : 0}:${item.calls
          .filter((entry) => toggled.get(entry.key) ?? openByDefault(entry.tool))
          .map((entry) => entry.key)
          .join(",")}`
      : "";
  const render = (item: NormalItem) => <Item item={item} context={context} tasks={tasks} open={isOpen(item)} onToggle={onToggle} signature={signature(item, tasks)} />;

  // A row asked for opens with its group, and the trace stops following so it stays in view.
  const [revealed, setRevealed] = useState<number | null>(null);
  if (reveal && reveal.nonce !== revealed) {
    setRevealed(reveal.nonce);
    const target = revealTarget(items, reveal);
    if (target) setFollow(false);
    if (target?.call) {
      const keys = [target.item.key, target.call.key];
      setToggled((previous) => new Map([...previous, ...keys.map((key) => [key, true] as const)]));
    }
  }
  useLayoutEffect(() => {
    const target = revealed !== null && reveal ? revealTarget(items, reveal) : null;
    if (!target) return;
    if (virtual) virtualRef.current?.scrollToIndex(target.index, { align: "center" });
    const show = () => {
      const row = scrollRef.current?.querySelector<HTMLElement>(`[data-testid="trace-item"][data-seq="${target.item.seq}"]`);
      const id = target.call?.tool.id ?? target.id ?? null;
      const call = id ? row?.querySelector<HTMLElement>(`[data-tool-call-id="${CSS.escape(id)}"] > summary, [data-tool-call-id="${CSS.escape(id)}"] button`) : null;
      const goal = call ?? row?.querySelector<HTMLElement>("button, summary, a") ?? null;
      (goal ?? row)?.scrollIntoView({ block: "center" });
      goal?.focus({ preventScroll: true });
    };
    requestAnimationFrame(() => requestAnimationFrame(show));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once per row asked for, on the items of that render
  }, [revealed]);

  const toEnd = () => {
    const element = scrollRef.current;
    if (!element) return;
    if (virtual && virtualRef.current && items.length) virtualRef.current.scrollToIndex(items.length - 1, { align: "end" });
    element.scrollTop = element.scrollHeight;
    lastTop.current = element.scrollTop;
  };

  // Keep the newest item in view while following, and when the tab is shown again (hidden, the trace cannot scroll).
  useLayoutEffect(() => {
    if (!follow || !shown || items.length === 0) return;
    toEnd();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- toEnd reads refs and `virtual`, which `items` decides
  }, [items, follow, shown, typing]);

  // The page only ever scrolls the trace down, to its end; a move up away from the end is the person's.
  const onScroll = () => {
    const element = scrollRef.current;
    if (!element) return;
    const top = element.scrollTop;
    const atEnd = element.scrollHeight - top - element.clientHeight <= END_SLACK;
    if (follow && !atEnd && top < lastTop.current - 2) setFollow(false);
    else if (!follow && atEnd && top > lastTop.current) setFollow(true);
    lastTop.current = top;
  };

  const empty = items.length === 0;

  return (
    <div className={cn("relative min-w-0", fill === "always" ? "flex min-h-0 flex-1 flex-col" : fill && "xl:flex xl:min-h-0 xl:flex-1 xl:flex-col")}>
      <div
        ref={scrollRef}
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label={t("label", { id: context.runId })}
        aria-busy={status === "connecting" || undefined}
        tabIndex={0}
        onScroll={onScroll}
        className={cn(
          "relative -mx-2 max-h-[min(70vh,44rem)] min-h-48 overflow-y-auto overscroll-contain px-2 pt-2 pb-3 focus-visible:outline-offset-[-2px] max-md:max-h-[min(65dvh,44rem)] max-md:overscroll-auto",
          fill === "always" ? "max-h-none min-h-0 flex-1 max-md:max-h-none max-md:overscroll-contain" : fill && "xl:max-h-none xl:min-h-0 xl:flex-1",
        )}
        data-testid="trace"
        data-virtual={virtual || undefined}
        data-follow={follow}
      >
        {rawLeft > 0 ? (
          <p className="pb-1 text-xs text-fg-subtle" data-testid="trace-raw-left">
            {t("rawLeft", { count: rawLeft })}
          </p>
        ) : null}
        {empty ? (
          <p className="py-2 text-sm text-muted-foreground" data-testid="trace-empty">
            {own.length > 0 ? t("nothing") : context.active || status === "connecting" ? tLog("waiting") : tLog("none")}
          </p>
        ) : virtual ? (
          <VirtualItems items={items} render={render} scrollRef={scrollRef} virtualRef={virtualRef} />
        ) : (
          <ol className="flex flex-col">
            {items.map((item) => (
              <li key={item.key} className={cn("relative", lineClass(item))} data-testid="trace-item" data-type={item.type} data-seq={item.seq}>
                {render(item)}
              </li>
            ))}
          </ol>
        )}
        {typing && !empty ? <TraceTyping /> : null}
      </div>
      {!follow && !empty ? (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="absolute bottom-3 left-1/2 -translate-x-1/2 shadow-popover"
          onClick={() => {
            setFollow(true);
            toEnd();
          }}
          data-testid="trace-latest"
        >
          <ArrowDown aria-hidden="true" />
          {t("latest")}
        </Button>
      ) : null}
    </div>
  );
}
