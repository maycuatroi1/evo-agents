"use client";

import { useQuery } from "@tanstack/react-query";
import { FileText, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { type DocVersion, MAX_DOC_BYTES } from "@/lib/doc-versions";
import { diffLines, diffStats } from "@/lib/line-diff";
import { textKind } from "@/lib/outputs";
import { cn } from "@/lib/utils";

import { DocDiff, DocDiffLegend } from "./doc-diff";
import { SafeMarkdown } from "./markdown";
import { Segmented } from "./segmented";
import { TrackedMarkdown } from "./tracked-markdown";

async function readDoc(url: string, signal: AbortSignal): Promise<string> {
  const response = await fetch(url, { signal, credentials: "same-origin" });
  if (!response.ok) throw new Error(`the hub answered ${response.status}`);
  return new TextDecoder("utf-8").decode(await response.arrayBuffer());
}

function useDocText(version: DocVersion | null) {
  const readable = version !== null && version.file.size <= MAX_DOC_BYTES;
  return useQuery({
    queryKey: ["chat-doc", version?.file.url],
    queryFn: ({ signal }) => readDoc(version!.file.url, signal),
    enabled: readable,
    staleTime: Infinity,
    retry: 1,
  });
}

export type DocHistory = { state: "complete" | "partial" | "failed" | "denied"; hidden: boolean; retrying: boolean; retry: () => void };

function RetryButton({ history, label }: { history: DocHistory | undefined; label: string }) {
  return (
    <Button type="button" variant="link" size="sm" className="h-auto px-0" disabled={history?.retrying} onClick={history?.retry} data-testid="doc-history-retry">
      {label}
    </Button>
  );
}

export type DocMode = "read" | "tracked" | "lines";

export function DocPanel({
  name,
  versions,
  pending = false,
  history,
  authorOf,
  onClose,
  className,
}: {
  name: string;
  versions: readonly DocVersion[];
  pending?: boolean;
  history?: DocHistory;
  authorOf: (version: DocVersion) => string;
  onClose: () => void;
  className?: string;
}) {
  const t = useTranslations("chats.doc");
  const incomplete = history?.state === "partial";
  const latest = versions.at(-1) ?? null;
  const latestKey = latest?.key ?? null;
  const markdown = textKind(latest?.file ?? { name, media_type: "" }) === "markdown";
  const changeMode: DocMode = markdown ? "tracked" : "lines";

  const [shownKey, setShownKey] = useState<string | null>(null);
  const [baseKey, setBaseKey] = useState<string | null>(null);
  const [picked, setPicked] = useState<DocMode | null>(null);
  const [compared, setCompared] = useState(false);
  const [reloaded, setReloaded] = useState(false);
  const [seenLatest, setSeenLatest] = useState<string | null>(latestKey);
  if (latestKey !== seenLatest) {
    setSeenLatest(latestKey);
    if (!incomplete && latestKey !== null && seenLatest !== null && versions.some((version) => version.key === seenLatest)) {
      const viewing = shownKey ?? seenLatest;
      setBaseKey(viewing !== latestKey ? viewing : (versions.at(-2)?.key ?? null));
      setShownKey(null);
      setPicked(changeMode);
      setReloaded(true);
    }
  }

  const shownIndex = shownKey === null ? -1 : versions.findIndex((version) => version.key === shownKey);
  const shown = shownIndex >= 0 ? versions[shownIndex] : latest;
  const earlier = versions.slice(0, shownIndex >= 0 ? shownIndex : Math.max(versions.length - 1, 0));
  const base = earlier.find((version) => version.key === baseKey) ?? earlier.at(-1) ?? null;
  const complete = earlier.length > 0 && !incomplete;
  if (complete && !pending && !compared) setCompared(true);
  let mode: DocMode = picked ?? (earlier.length > 0 && (complete || compared) ? changeMode : "read");
  if (mode === "tracked" && !markdown) mode = "lines";
  if (base === null) mode = "read";

  const comparing = mode !== "read" && base !== null;
  const tooBig = shown !== null && (shown.file.size > MAX_DOC_BYTES || (comparing && base.file.size > MAX_DOC_BYTES));
  const current = useDocText(shown);
  const before = useDocText(comparing ? base : null);
  const ready = current.data !== undefined && (!comparing || before.data !== undefined);
  const lines = useMemo(
    () => (comparing && current.data !== undefined && before.data !== undefined ? diffLines(before.data, current.data) : null),
    [comparing, current.data, before.data],
  );
  const stats = lines ? diffStats(lines) : null;

  useEffect(() => {
    if (!reloaded) return;
    const timer = window.setTimeout(() => setReloaded(false), 8000);
    return () => window.clearTimeout(timer);
  }, [reloaded, latestKey]);

  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    panel.current?.focus();
  }, []);

  const hidden = history?.hidden === true && !shown;
  const heading = hidden ? t("sheet") : name;
  const label = (version: DocVersion, index: number) => t("version", { number: index + 1, author: authorOf(version), at: new Date(version.at) });
  const modes: { value: DocMode; label: string; testId: string }[] = [{ value: "read", label: t("read"), testId: "doc-mode-read" }];
  if (earlier.length > 0) {
    if (markdown) modes.push({ value: "tracked", label: t("tracked"), testId: "doc-mode-tracked" });
    modes.push({ value: "lines", label: t("lines"), testId: "doc-mode-lines" });
  }

  return (
    <section
      ref={panel}
      tabIndex={-1}
      aria-labelledby="doc-title"
      className={cn("flex min-h-0 flex-col overflow-hidden outline-none", className)}
      data-testid="doc-panel"
      data-doc={hidden ? undefined : name}
      data-mode={shown ? mode : undefined}
    >
      <header className="flex items-center gap-2 border-b px-4 py-2.5">
        <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <h2 id="doc-title" className="min-w-0 flex-1 truncate text-sm font-semibold" title={heading}>
          {heading}
        </h2>
        <Button type="button" variant="ghost" size="icon-sm" aria-label={t("close")} onClick={onClose} data-testid="doc-close">
          <X aria-hidden="true" />
        </Button>
      </header>
      {shown ? (
        <div className="flex flex-wrap items-center gap-2 border-b px-4 py-2 text-xs">
          <Segmented<DocMode> label={t("modeLabel")} value={mode} onChange={setPicked} options={modes} />
          <label className="flex min-w-0 max-w-full items-center gap-1.5">
            <span className="sr-only">{t("shownLabel")}</span>
            <NativeSelect
              size="sm"
              className="max-w-[16rem]"
              value={shown.key}
              onChange={(event) => {
                setShownKey(event.target.value);
                setBaseKey(null);
              }}
              data-testid="doc-version"
            >
              {versions.map((version, index) => (
                <NativeSelectOption key={version.key} value={version.key}>
                  {label(version, index)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </label>
          {comparing ? (
            <label className="flex min-w-0 max-w-full items-center gap-1.5">
              <span className="text-muted-foreground">{t("against")}</span>
              <NativeSelect size="sm" className="max-w-[16rem]" value={base.key} onChange={(event) => setBaseKey(event.target.value)} data-testid="doc-base">
                {earlier.map((version, index) => (
                  <NativeSelectOption key={version.key} value={version.key}>
                    {label(version, index)}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </label>
          ) : null}
          {stats ? (
            <span className="ml-auto font-mono tabular-nums" data-testid="doc-stats">
              <span className="text-success">+{stats.added}</span> <span className="text-danger">−{stats.removed}</span>
            </span>
          ) : null}
        </div>
      ) : null}
      {incomplete ? (
        <p role="status" className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b px-4 py-1.5 text-xs text-danger" data-testid="doc-history-partial">
          <span className="min-w-0 flex-1">{t("historyPartial")}</span>
          <RetryButton history={history} label={t("retry")} />
        </p>
      ) : null}
      <p role="status" aria-live="polite" className={cn("border-b bg-brand-soft px-4 py-1.5 text-xs", !reloaded && "sr-only")} data-testid="doc-reloaded">
        {reloaded && latest ? t("reloaded", { author: authorOf(latest) }) : ""}
      </p>
      <div className="min-h-0 flex-1 overflow-auto bg-card" tabIndex={0} role="region" aria-label={t("bodyLabel", { name: heading })} data-testid="doc-body">
        {!shown ? (
          pending ? (
            <p role="status" className="p-4 text-sm text-muted-foreground">
              {t("loading")}
            </p>
          ) : history?.state === "failed" ? (
            <p role="alert" className="p-4 text-sm text-muted-foreground" data-testid="doc-history-failed">
              {t("historyFailed")} <RetryButton history={history} label={t("retry")} />
            </p>
          ) : (
            <p className="p-4 text-sm text-muted-foreground" data-testid={hidden ? "doc-denied" : undefined}>
              {hidden ? t("historyDenied") : t("gone")}
            </p>
          )
        ) : tooBig ? (
          <p className="p-4 text-sm text-muted-foreground" data-testid="doc-too-big">
            {t("tooBig")}
          </p>
        ) : current.isError || before.isError ? (
          <p className="p-4 text-sm text-muted-foreground">
            {t("readFailed")}{" "}
            <Button
              type="button"
              variant="link"
              size="sm"
              className="h-auto px-0"
              onClick={() => void Promise.all([current, before].filter((read) => read.isError).map((read) => read.refetch()))}
            >
              {t("retry")}
            </Button>
          </p>
        ) : !ready || current.data === undefined ? (
          <p role="status" className="p-4 text-sm text-muted-foreground">
            {t("loading")}
          </p>
        ) : mode === "tracked" && before.data !== undefined ? (
          <div className="flex flex-col gap-3 px-4 py-3 sm:px-6">
            <DocDiffLegend tracked />
            <TrackedMarkdown before={before.data} after={current.data} className="max-w-[72ch]" testId="doc-tracked" />
          </div>
        ) : mode === "lines" && lines ? (
          <div className="flex flex-col gap-2 p-2">
            <DocDiffLegend />
            <DocDiff lines={lines} />
          </div>
        ) : markdown ? (
          <div className="px-4 py-3 sm:px-6">
            <SafeMarkdown className="max-w-[72ch]" testId="doc-markdown">
              {current.data}
            </SafeMarkdown>
          </div>
        ) : (
          <pre className="px-4 py-3 font-mono text-[13px] leading-5 whitespace-pre-wrap text-foreground [overflow-wrap:anywhere]" data-testid="doc-text">
            {current.data}
          </pre>
        )}
      </div>
    </section>
  );
}
