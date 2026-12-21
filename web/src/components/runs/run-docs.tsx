"use client";

import { useQueries } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { type ReactNode, useCallback, useRef, useState } from "react";

import { InFrame } from "@/components/data/data-card";
import { OpenDocContext } from "@/components/data/doc-buttons";
import { DocPanel, type DocHistory } from "@/components/data/doc-panel";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { type DocVersion, mergeVersions, runDocVersionsQuery } from "@/lib/doc-versions";
import type { ApiSource } from "@/lib/queries";

const REFRESH_MS = 3000;
const DENIED_KINDS: readonly string[] = ["unauthorized", "forbidden", "not_found"];

export function RunDocs({
  project,
  runIds,
  live,
  title,
  children,
  api = browserApi,
}: {
  project: string;
  runIds: readonly number[];
  live: boolean;
  title: string;
  children: ReactNode;
  api?: ApiSource;
}) {
  const t = useTranslations("chats.doc");
  const [doc, setDoc] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const openDoc = useCallback((name: string) => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setDoc(name);
  }, []);
  return (
    <OpenDocContext.Provider value={openDoc}>
      {children}
      <Sheet open={doc !== null} onOpenChange={(open) => (open ? undefined : setDoc(null))}>
        <SheetContent
          side="right"
          showCloseButton={false}
          className="gap-0 p-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl"
          onCloseAutoFocus={(event) => {
            // The sheet traps the focus until it has closed: only then can the button that opened it take it back.
            if (opener.current?.isConnected) {
              event.preventDefault();
              opener.current.focus();
            }
          }}
          data-testid="run-doc-sheet"
        >
          <SheetTitle className="sr-only">{t("sheet")}</SheetTitle>
          <InFrame>
            {doc !== null ? (
              <RunDocPanel key={doc} api={api} project={project} runIds={runIds} live={live} name={doc} title={title} onClose={() => setDoc(null)} />
            ) : null}
          </InFrame>
        </SheetContent>
      </Sheet>
    </OpenDocContext.Provider>
  );
}

function RunDocPanel({
  api,
  project,
  runIds,
  live,
  name,
  title,
  onClose,
}: {
  api: ApiSource;
  project: string;
  runIds: readonly number[];
  live: boolean;
  name: string;
  title: string;
  onClose: () => void;
}) {
  const t = useTranslations("chats.doc");
  const lists = useQueries({ queries: runIds.map((runId) => runDocVersionsQuery(api, project, runId, name, live ? REFRESH_MS : false)) });
  const denied = lists.map((list) => list.isError && isApiError(list.error) && DENIED_KINDS.includes(list.error.kind));
  const failed = lists.map((list, index) => list.isError && !denied[index]);
  const versions = mergeVersions(...lists.map((list, index) => (denied[index] ? [] : (list.data ?? []))));
  const state: DocHistory["state"] = failed.includes(true) ? (versions.length > 0 ? "partial" : "failed") : versions.length === 0 && denied.includes(true) ? "denied" : "complete";
  const history: DocHistory = {
    state,
    retrying: lists.some((list, index) => failed[index] && list.isFetching),
    retry: () => lists.forEach((list, index) => (failed[index] ? void list.refetch() : undefined)),
  };
  const authorOf = (version: DocVersion) =>
    version.author === null ? t("byAgent") : version.author.kind === "agent" ? version.author.name : (version.author.login ?? version.author.name);
  return (
    <>
      <SheetDescription className="sr-only">{state === "denied" ? t("sheet") : t("sheetBody", { name, title })}</SheetDescription>
      <DocPanel name={name} versions={versions} pending={lists.some((list) => list.isPending)} history={history} authorOf={authorOf} onClose={onClose} className="h-full" />
    </>
  );
}
