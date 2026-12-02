"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { usePrefs } from "@/components/ui/PrefsProvider";
import type { PilotReport } from "@/lib/pilot/metrics";
import { ReportLead, ReportTable } from "./ReportTable";

/** One printable page of a pilot's report. The buttons hide when printing. */
export function PilotPrint({ id, from, to }: { id: string; from: string; to: string }) {
  const { t } = usePrefs();
  const [report, setReport] = useState<PilotReport | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const q = [from && `from=${encodeURIComponent(from)}`, to && `to=${encodeURIComponent(to)}`].filter(Boolean).join("&");
    api<{ report: PilotReport }>(`/api/pilots/${id}?${q}`)
      .then((r) => setReport(r.report))
      .catch((e: Error) => setError(e.message));
  }, [id, from, to]);
  return (
    <main className="mx-auto flex max-w-[900px] flex-col gap-4 bg-white p-8 text-black print:p-0">
      <div className="flex gap-3 print:hidden">
        <Button variant="primary" onClick={() => window.print()}>
          {t("pilot.printNow")}
        </Button>
        <Link href="/pilot" className="self-center text-sm underline">
          {t("pilot.back")}
        </Link>
      </div>
      {error && <p role="alert">{error}</p>}
      {report && (
        <>
          <h1 className="m-0 text-2xl font-semibold">
            {t("page.pilot")}: {report.pilot.name}
          </h1>
          <ReportLead report={report} />
          <ReportTable report={report} />
        </>
      )}
    </main>
  );
}
