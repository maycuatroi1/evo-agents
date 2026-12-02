"use client";

import { budgetCheck, imcFileName, imcMarkdown, unsourcedClaims, type ImcLabels, type ImcPlan } from "@/lib/create/imc";
import type { Translate } from "@/lib/i18n";
import { PaperLabel } from "../ui/ArtifactFrame";
import { Button } from "../ui/Button";
import { Markdown } from "../ui/Markdown";
import { useT } from "../ui/PrefsProvider";

// The IMC plan the crew assembled, on the Research step: as Markdown on the paper sheet (tables for the channels, the
// media budget and the KPIs, each claim linked to its sources or marked without one, the list of sources), with what
// is still missing said above it, and exported as a Markdown or JSON file.

export function imcLabels(t: Translate): ImcLabels {
  return {
    title: t("imc.title"),
    summary: t("imc.summary"),
    market: t("imc.market"),
    competitors: t("imc.competitors"),
    positioning: t("imc.positioning"),
    channels: t("imc.channels"),
    channel: t("imc.channel"),
    role: t("imc.role"),
    phase: t("imc.phase"),
    budget: t("imc.budget"),
    total: t("imc.total"),
    amount: t("imc.amount"),
    share: t("imc.share"),
    unallocated: t("imc.unallocated"),
    kpis: t("imc.kpis"),
    kpi: t("imc.kpi"),
    target: t("imc.target"),
    unit: t("imc.unit"),
    sources: t("imc.sources"),
    noSource: t("imc.noSource"),
    none: t("imc.none"),
  };
}

function download(name: string, type: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function ImcPlanDoc({ plan, title }: { plan: ImcPlan; title: string }) {
  const t = useT();
  const text = imcMarkdown(plan, { title, labels: imcLabels(t) });
  const unsourced = unsourcedClaims(plan).length;
  const gap = plan.budget ? budgetCheck(plan.budget).gap : 0;
  return (
    <section aria-label={t("imc.title")} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="m-0 text-[15px] font-semibold">{t("imc.title")}</h3>
        <span className="rounded-md border border-line-2 px-[7px] py-[3px] font-mono text-[11px] text-ink-2">{t("imc.sourcesN", { n: plan.sources.length })}</span>
        <span className="flex-1" />
        <Button size="sm" onClick={() => download(imcFileName(title, "md"), "text/markdown;charset=utf-8", text)}>
          {t("imc.exportMd")}
        </Button>
        <Button size="sm" onClick={() => download(imcFileName(title, "json"), "application/json", `${JSON.stringify(plan, null, 2)}\n`)}>
          {t("imc.exportJson")}
        </Button>
      </div>
      {(unsourced > 0 || (plan.budget && Math.abs(gap) > 0.005 * Math.max(1, plan.budget.total))) && (
        <ul role="status" className="m-0 flex list-none flex-col gap-1 rounded-xl border border-warn bg-warn-soft p-3 text-[13px] text-ink">
          {unsourced > 0 && <li>{t("imc.unsourcedN", { n: unsourced })}</li>}
          {plan.budget && Math.abs(gap) > 0.005 * Math.max(1, plan.budget.total) && <li>{t("imc.budgetGap")}</li>}
        </ul>
      )}
      <article className="flex flex-col gap-2 rounded-xl border border-paper-line bg-paper px-6 py-7 text-paper-ink shadow-[0_10px_30px_rgba(0,0,0,.18)]">
        <PaperLabel>{t("imc.title")}</PaperLabel>
        <Markdown text={text} paper />
      </article>
    </section>
  );
}
