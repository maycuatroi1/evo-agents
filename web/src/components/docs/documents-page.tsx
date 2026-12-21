"use client";

import { Archive, BookOpen, Folder, Plus } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useId, useMemo } from "react";

import { Pager } from "@/components/data/pager";
import { useCursorTrail, useUrlView } from "@/components/data/url-state";
import { usePagedQuery } from "@/components/data/use-paged-query";
import { DataCard, DataToolbar } from "@/components/data/data-card";
import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { Identifier, NAME_LINK } from "@/components/data/identifier";
import { SearchField } from "@/components/data/search-field";
import { When } from "@/components/data/when";
import { Banner } from "@/components/feedback/banner";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView } from "@/components/states/query-view";
import { EmptyState, NoResults, TableSkeleton } from "@/components/states/states";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

import { type DocsDocumentSummary, type DocsFolder, type DocsFolderPage, type DocsView, docsFolderQuery } from "./api";
import { DocumentBadges } from "./document-badges";
import { useDocsViewer } from "./hooks";
import { documentHref, documentsHref, newDocumentHref } from "./links";
import { canWrite, docsViewSearch, folderCrumbs, parseDocsView } from "./model";

const NARROW_HIDDEN = { latest_version: "hidden sm:table-cell", updated_by: "hidden md:table-cell", updated_at: "hidden sm:table-cell" };

type Row = { kind: "folder"; folder: DocsFolder } | { kind: "document"; doc: DocsDocumentSummary };

function rowsOf(page: DocsFolderPage): Row[] {
  return [
    ...page.folders.map((folder): Row => ({ kind: "folder", folder })),
    ...page.documents.map((doc): Row => ({ kind: "document", doc })),
  ];
}

function FolderName({ project, folder }: { project: string; folder: DocsFolder }) {
  const t = useTranslations("docs.documents");
  return (
    <CellMain sub={t("folderCount", { count: folder.documents })}>
      <span className="flex min-w-0 items-center gap-2">
        <Folder aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
        <Link href={documentsHref(project, folder.path)} className={`${NAME_LINK} truncate`} data-folder-link={folder.path}>
          {folder.name}
        </Link>
      </span>
    </CellMain>
  );
}

function DocumentName({ project, doc, searching }: { project: string; doc: DocsDocumentSummary; searching: boolean }) {
  const where = searching && doc.folder ? `${doc.folder}, ${doc.slug}` : doc.slug;
  return (
    <CellMain sub={<span className="font-mono">{where}</span>} subTitle={where}>
      <span className="flex min-w-0 items-center gap-2">
        <Link href={documentHref(project, doc.slug)} className={`${NAME_LINK} truncate`} data-document-link={doc.slug}>
          {doc.title}
        </Link>
        <DocumentBadges doc={doc} />
      </span>
    </CellMain>
  );
}

function DocumentsTable({ project, page, searching }: { project: string; page: DocsFolderPage; searching: boolean }) {
  const t = useTranslations("docs.documents");
  const rows = useMemo(() => rowsOf(page), [page]);
  const columns = useMemo(() => {
    const helper = dataTableColumns<Row>();
    return helper.columns([
      helper.display({
        id: "title",
        header: () => t("columns.document"),
        meta: { primary: true },
        cell: ({ row }) =>
          row.original.kind === "folder" ? (
            <FolderName project={project} folder={row.original.folder} />
          ) : (
            <DocumentName project={project} doc={row.original.doc} searching={searching} />
          ),
      }),
      helper.display({
        id: "latest_version",
        header: () => t("columns.version"),
        cell: ({ row }) => (row.original.kind === "document" ? <Identifier value={`v${row.original.doc.latest_version}`} /> : null),
      }),
      helper.display({
        id: "updated_by",
        header: () => t("columns.updatedBy"),
        cell: ({ row }) => (row.original.kind === "document" ? <span>{row.original.doc.updated_by}</span> : null),
      }),
      helper.display({
        id: "updated_at",
        header: () => t("columns.updatedAt"),
        meta: { numeric: true },
        cell: ({ row }) => (
          <When value={row.original.kind === "folder" ? row.original.folder.updated_at : row.original.doc.updated_at} />
        ),
      }),
    ]);
  }, [t, project, searching]);
  return (
    <DataTable
      data={rows}
      columns={columns}
      caption={t("caption", { project })}
      getRowId={(row) => (row.kind === "folder" ? `folder:${row.folder.path}` : row.doc.slug)}
      columnClassNames={NARROW_HIDDEN}
      testId="docs-documents-table"
      mobile={(row) =>
        row.kind === "folder"
          ? {
              title: (
                <span className="flex min-w-0 items-center gap-2">
                  <Folder aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
                  {row.folder.name}
                </span>
              ),
              titleText: row.folder.name,
              href: documentsHref(project, row.folder.path),
              meta: t("folderCount", { count: row.folder.documents }),
              data: { "folder-path": row.folder.path },
            }
          : {
              title: row.doc.title,
              titleText: row.doc.title,
              href: documentHref(project, row.doc.slug),
              meta: [row.doc.slug, `v${row.doc.latest_version}`, row.doc.updated_by].join(", "),
              data: { "document-slug": row.doc.slug },
            }
      }
    />
  );
}

function FolderTrail({ project, title, folder }: { project: string; title: string; folder: string }) {
  const t = useTranslations("docs.documents");
  const crumbs = folderCrumbs(folder);
  if (crumbs.length === 0) return null;
  return (
    <Breadcrumb aria-label={t("folders")} data-testid="docs-folder-trail">
      <BreadcrumbList>
        <BreadcrumbItem>
          <BreadcrumbLink asChild>
            <Link href={documentsHref(project)}>{title}</Link>
          </BreadcrumbLink>
        </BreadcrumbItem>
        {crumbs.map((crumb, index) => (
          <BreadcrumbItem key={crumb.path} className="min-w-0">
            <BreadcrumbSeparator />
            {index === crumbs.length - 1 ? (
              <BreadcrumbPage className="truncate">{crumb.name}</BreadcrumbPage>
            ) : (
              <BreadcrumbLink asChild>
                <Link href={documentsHref(project, crumb.path)} className="truncate">
                  {crumb.name}
                </Link>
              </BreadcrumbLink>
            )}
          </BreadcrumbItem>
        ))}
      </BreadcrumbList>
    </Breadcrumb>
  );
}

function viewKey(view: DocsView): string {
  return JSON.stringify({ ...view, cursor: "" });
}

export function DocumentsPage({ project, title, initialError }: { project: string; title: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("docs.documents");
  const ids = useId();
  const { view, go } = useUrlView(parseDocsView);
  const { state, stale: busy } = usePagedQuery(docsFolderQuery(browserApi, project, view), initialError);
  const trail = useCursorTrail(viewKey(view), view.cursor);
  const viewer = useDocsViewer(project);
  const writer = canWrite(viewer);
  const here = folderCrumbs(view.folder).at(-1)?.name;
  const show = (next: Partial<DocsView>, mode: "push" | "replace") => go(docsViewSearch({ ...view, cursor: "", ...next }), mode);
  const page = (cursor: string) => {
    show({ cursor }, "replace");
    document.getElementById(`${ids}-results`)?.scrollIntoView({ block: "start" });
  };
  const create = writer ? (
    <Button asChild>
      <Link href={newDocumentHref(project, view.folder)} data-testid="docs-new">
        <Plus aria-hidden="true" />
        {t("new")}
      </Link>
    </Button>
  ) : null;
  const actions = (
    <>
      <Button
        variant="outline"
        aria-pressed={view.archived}
        onClick={() => show({ archived: !view.archived }, "replace")}
        data-testid="docs-show-archived"
      >
        <Archive aria-hidden="true" />
        {t("showArchived")}
      </Button>
      {create}
    </>
  );
  const toolbar = (data: DocsFolderPage) => (
    <DataToolbar
      label={t("searchLabel")}
      count={t("total", { count: data.total })}
      countTestId="docs-documents-total"
    >
      <SearchField
        value={view.q}
        onCommit={(q) => show({ q }, "replace")}
        label={t("searchLabel")}
        placeholder={here ? t("searchIn", { folder: here }) : t("searchAll")}
        clearLabel={t("searchClear")}
        maxLength={200}
        controls={`${ids}-results`}
        className="w-full sm:max-w-sm"
        testId="docs-search"
      />
    </DataToolbar>
  );
  return (
    <div className="flex flex-col gap-6" data-testid="docs-documents">
      <div className="flex flex-col gap-2">
        <FolderTrail project={project} title={title} folder={view.folder} />
        <PageHeader title={here ?? title} actions={actions} />
      </div>
      {viewer && !writer ? (
        <Banner icon={BookOpen} title={t("readerTitle", { project })} testId="docs-read-only">
          {t("readerText")}
        </Banner>
      ) : null}
      <QueryView state={state} loading={<TableSkeleton rows={3} toolbar />}>
        {(data) => {
          const empty = data.documents.length === 0 && data.folders.length === 0 && view.cursor === "";
          if (empty && !view.q && !view.folder) {
            return (
              <EmptyState
                icon={BookOpen}
                title={t("emptyTitle")}
                description={writer ? undefined : t("emptyReader")}
                testId="docs-documents-empty"
              >
                {create}
              </EmptyState>
            );
          }
          return (
            <section id={`${ids}-results`} aria-labelledby={`${ids}-results-title`} className="scroll-mt-20">
              <h2 id={`${ids}-results-title`} className="sr-only">
                {t("caption", { project })}
              </h2>
              <DataCard
                testId="docs-documents-card"
                busy={busy}
                toolbar={toolbar(data)}
                footer={
                  <Pager
                    label={here ?? title}
                    page={trail.page}
                    count={data.documents.length}
                    hasNext={data.next_cursor !== null}
                    canGoBack={trail.canGoBack}
                    atStart={view.cursor === ""}
                    busy={busy}
                    onNext={() => {
                      if (!data.next_cursor) return;
                      trail.forward();
                      page(data.next_cursor);
                    }}
                    onPrevious={() => page(trail.back())}
                    onFirst={() => page("")}
                  />
                }
              >
                {empty ? (
                  view.q ? (
                    <NoResults
                      title={t("noMatch")}
                      filters={[{ label: t("searchLabel"), value: view.q }]}
                      onClear={() => show({ q: "" }, "replace")}
                      testId="docs-documents-no-match"
                    />
                  ) : (
                    <EmptyState icon={Folder} title={t("emptyFolder")} testId="docs-folder-empty">
                      {create}
                    </EmptyState>
                  )
                ) : (
                  <DocumentsTable project={project} page={data} searching={view.q !== ""} />
                )}
              </DataCard>
            </section>
          );
        }}
      </QueryView>
    </div>
  );
}
