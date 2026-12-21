"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Archive, ArchiveRestore, BookOpen, Folder, History, Pencil } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Identifier } from "@/components/data/identifier";
import { SandboxButton } from "@/components/data/sandbox";
import { TabNav } from "@/components/data/tab-nav";
import { useVisibilityName } from "@/components/data/visibility";
import { When } from "@/components/data/when";
import { notify } from "@/components/feedback/toast";
import { PageHeader } from "@/components/shell/page-header";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";

import { archiveDocument, type DocsDocument, sandboxDocument } from "./api";
import { DocumentBadges } from "./document-badges";
import { signInAgainOn401, useDocsViewer } from "./hooks";
import { documentHref, documentsHref, editHref, historyHref } from "./links";
import { canArchive, canWrite } from "./model";

export type DocumentTab = "read" | "history" | "edit";

export const DOCUMENT_COLUMN = "mx-auto flex w-full max-w-4xl flex-col gap-6";

export const PAGE_COLUMN = "mx-auto flex w-full max-w-screen-2xl flex-col gap-6";

function ArchiveButton({ project, doc }: { project: string; doc: DocsDocument }) {
  const t = useTranslations("docs.head");
  const queryClient = useQueryClient();
  const archived = Boolean(doc.archived_at);
  const change = useMutation({
    mutationFn: (next: boolean) => archiveDocument(browserApi(), project, doc.slug, next),
    onSuccess: (_, next) => {
      notify({ tone: "success", text: next ? t("archivedNow", { title: doc.title }) : t("restored", { title: doc.title }) });
      void queryClient.invalidateQueries();
    },
    onError: (error) => {
      signInAgainOn401(error);
      notify({ tone: "error", text: t("archiveFailed"), detail: isApiError(error) ? error.info.message : null });
    },
  });
  return (
    <Button
      variant="outline"
      aria-busy={change.isPending || undefined}
      disabled={change.isPending}
      onClick={() => change.mutate(!archived)}
      data-testid="docs-archive"
    >
      {archived ? <ArchiveRestore aria-hidden="true" /> : <Archive aria-hidden="true" />}
      {archived ? t("unarchive") : t("archive")}
    </Button>
  );
}

export function DocumentHead({
  project,
  doc,
  current,
  shown,
  actions,
}: {
  project: string;
  doc: DocsDocument;
  current: DocumentTab;
  shown?: { number: number; author: string; created_at: string };
  actions?: ReactNode;
}) {
  const t = useTranslations("docs.head");
  const visibility = useVisibilityName();
  const viewer = useDocsViewer(project);
  const writer = canWrite(viewer) && !doc.archived_at;
  const admin = canArchive(viewer);
  const version = shown ?? { number: doc.latest_version, author: doc.updated_by, created_at: doc.updated_at };
  const level = typeof doc.label.level === "string" ? doc.label.level : null;
  const sub = (
    <>
      {t("version", { number: version.number, latest: doc.latest_version, author: version.author })}{" "}
      <When value={version.created_at} />
      {level ? `, ${t("visibility", { level: visibility(level) })}` : null}
    </>
  );
  const edit =
    writer && current !== "edit" ? (
      <Button asChild variant="secondary">
        <Link href={editHref(project, doc.slug)} data-testid="docs-edit">
          <Pencil aria-hidden="true" />
          {t("edit")}
        </Link>
      </Button>
    ) : null;
  const tabs = [
    { id: "read", label: t("tabs.read"), href: documentHref(project, doc.slug), icon: BookOpen },
    {
      id: "history",
      label: t("tabs.history"),
      href: historyHref(project, doc.slug),
      icon: History,
      count: doc.versions.length,
      countLabel: t("tabs.versions", { count: doc.versions.length }),
    },
    ...(current === "edit" ? [{ id: "edit", label: t("tabs.edit"), href: editHref(project, doc.slug), icon: Pencil }] : []),
  ];
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title={doc.title}
        tags={
          <>
            <Identifier value={doc.slug} testId="docs-slug" />
            {doc.folder ? (
              <Link
                href={documentsHref(project, doc.folder)}
                className="inline-flex min-w-0 items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                data-testid="docs-folder"
              >
                <Folder aria-hidden="true" className="size-3.5 shrink-0" />
                <span className="truncate">{doc.folder}</span>
              </Link>
            ) : null}
            <DocumentBadges doc={doc} />
          </>
        }
        sub={sub}
        actions={
          <>
            {actions}
            {admin ? (
              <>
                <SandboxButton item={doc} put={(sandboxed) => sandboxDocument(browserApi(), project, doc.slug, sandboxed)} />
                <ArchiveButton project={project} doc={doc} />
              </>
            ) : null}
            {edit}
          </>
        }
        testId="docs-document-head"
      />
      <TabNav label={t("tabs.label", { title: doc.title })} tabs={tabs} current={current} testId="docs-document-tabs" tabTestId="docs-tab" />
    </div>
  );
}
