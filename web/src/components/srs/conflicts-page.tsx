"use client";

import { useQueries } from "@tanstack/react-query";
import { FileText, ListChecks, RotateCw, SearchCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { NAME_LINK } from "@/components/data/identifier";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { EmptyState, ListSkeleton, LoadingState } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

import { type SrsDocumentSummary, srsDocumentsQuery, srsFindingsQuery } from "./api";
import { FindingItem } from "./finding-item";
import { FindingsGroup } from "./findings-card";
import { type DocumentFindings, documentsByConflicts, groupFindings } from "./findings-model";
import { documentHref, documentsHref, reviewsHref } from "./links";

type Row = DocumentFindings<SrsDocumentSummary> & { isError: boolean; refetch: () => unknown };

/** One document's findings: those to decide, the other open ones and the settled ones, as a version's Findings card. */
function DocumentConflicts({ project, row }: { project: string; row: Row }) {
  const tf = useTranslations("srs.findings");
  const { document: doc, findings } = row;
  const groups = findings ? groupFindings(findings) : null;
  return (
    <Card size="sm" data-testid="srs-conflicts-document" data-slug={doc.slug} data-state={groups ? "ready" : row.isError ? "error" : "loading"}>
      <CardHeader>
        <CardTitle>
          <h2>
            <Link href={documentHref(project, doc.slug)} className={NAME_LINK}>
              {doc.title}
            </Link>
          </h2>
        </CardTitle>
        {groups ? (
          <p className="text-xs text-muted-foreground" data-testid="srs-conflicts-document-counts">
            {tf("counts", { decide: groups.decide.length, open: groups.open.length, settled: groups.settled.length })}
          </p>
        ) : null}
      </CardHeader>
      <CardContent className="flex min-w-0 flex-col gap-4">
        {groups ? (
          <>
            {groups.decide.length > 0 ? (
              <FindingsGroup title={tf("groups.decide")} count={groups.decide.length} tone="attention" testId="srs-findings-decide">
                {groups.decide.map((finding) => (
                  <FindingItem key={finding.id} project={project} slug={doc.slug} finding={finding} />
                ))}
              </FindingsGroup>
            ) : null}
            {groups.open.length > 0 ? (
              <FindingsGroup title={tf("groups.open")} count={groups.open.length} tone="neutral" testId="srs-findings-open">
                {groups.open.map((finding) => (
                  <FindingItem key={finding.id} project={project} slug={doc.slug} finding={finding} />
                ))}
              </FindingsGroup>
            ) : null}
            {groups.settled.length > 0 ? (
              <FindingsGroup title={tf("groups.settled")} count={groups.settled.length} tone="neutral" testId="srs-findings-settled">
                {groups.settled.map((finding) => (
                  <FindingItem key={finding.id} project={project} slug={doc.slug} finding={finding} />
                ))}
              </FindingsGroup>
            ) : null}
          </>
        ) : row.isError ? (
          <div role="alert" className="flex flex-wrap items-center gap-x-3 gap-y-2 text-[13px] leading-[18px] text-danger" data-testid="srs-findings-error">
            <TriangleAlert className="size-4 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1 basis-48">{tf("failed")}</span>
            <Button type="button" variant="secondary" size="sm" onClick={() => void row.refetch()}>
              <RotateCw aria-hidden="true" />
              {tf("retry")}
            </Button>
          </div>
        ) : (
          <LoadingState>
            <ListSkeleton rows={2} />
          </LoadingState>
        )}
      </CardContent>
    </Card>
  );
}

function ConflictList({ project, documents }: { project: string; documents: SrsDocumentSummary[] }) {
  const t = useTranslations("srs.conflicts");
  const reads = useQueries({ queries: documents.map((doc) => srsFindingsQuery(browserApi, project, doc.slug)) });
  const rows = documentsByConflicts<SrsDocumentSummary>(
    documents.map((doc, index) => ({
      document: doc,
      findings: reads[index]?.data,
      isError: reads[index]?.isError ?? false,
      refetch: () => reads[index]?.refetch(),
    })),
  ) as Row[];
  const read = reads.every((query) => query.data !== undefined);
  const totals = rows.reduce(
    (sum, row) => {
      const groups = row.findings ? groupFindings(row.findings) : null;
      return groups
        ? { decide: sum.decide + groups.decide.length, open: sum.open + groups.open.length, settled: sum.settled + groups.settled.length }
        : sum;
    },
    { decide: 0, open: 0, settled: 0 },
  );
  if (documents.length === 0 || (read && rows.length === 0)) {
    return (
      <EmptyState
        icon={SearchCheck}
        title={documents.length === 0 ? t("noDocuments") : t("emptyTitle")}
        description={documents.length === 0 ? null : t("emptyText")}
        testId="srs-conflicts-empty"
      />
    );
  }
  return (
    <div className="flex min-w-0 flex-col gap-4">
      {read ? (
        <p className="text-xs text-muted-foreground" aria-live="polite" data-testid="srs-conflicts-counts">
          {t("counts", { ...totals, documents: rows.length })}
        </p>
      ) : null}
      {rows.map((row) => (
        <DocumentConflicts key={row.document.slug} project={project} row={row} />
      ))}
    </div>
  );
}

/**
 * The conflicts @ba found in every SRS document of the project that is not archived (the findings of
 * evo_agents.hub.server.srs.service.findings), on one page of the Business cycle: per document, those to decide first,
 * then the other open ones, then the settled ones. An open finding to decide holds the approval of its document; it is
 * settled in its settle chat or from the review of a use case, and an admin waives it with `evo-agents hub srs waive`.
 * Nothing here settles or waives one.
 */
export function ConflictsPage({ project, title, initialError }: { project: string; title: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("srs.conflicts");
  const state = useHubQuery(srsDocumentsQuery(browserApi, project), initialError);
  return (
    <div className="flex flex-col gap-6" data-testid="srs-conflicts">
      <PageHeader
        title={title}
        sub={t("description")}
        actions={
          <>
            <Button asChild variant="ghost">
              <Link href={reviewsHref(project)} data-testid="srs-conflicts-reviews">
                <ListChecks aria-hidden="true" />
                {t("reviews")}
              </Link>
            </Button>
            <Button asChild variant="ghost">
              <Link href={documentsHref(project)} data-testid="srs-conflicts-documents">
                <FileText aria-hidden="true" />
                {t("documents")}
              </Link>
            </Button>
          </>
        }
      />
      <QueryView state={state} loading={<ListSkeleton rows={4} />}>
        {(documents) => <ConflictList project={project} documents={documents} />}
      </QueryView>
    </div>
  );
}
