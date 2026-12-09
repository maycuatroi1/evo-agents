"use client";

import { Chip } from "@/components/ui/Chip";
import { usePrefs } from "@/components/ui/PrefsProvider";
import type { FlowViewData } from "./types";

/** The versions and cuts the flow's outputs wrote, newest first, each with the run and the person that made it. */
export function FlowVersions({ versions, campaignId }: { versions: FlowViewData["versions"]; campaignId: string }) {
  const { t, locale } = usePrefs();
  const when = (d: string) => new Date(d).toLocaleString(locale === "vi" ? "vi-VN" : "en-GB", { dateStyle: "short", timeStyle: "short" });
  if (!versions.length) return <p className="m-0 p-4 text-sm text-muted">{t("flow.versions.none")}</p>;
  return (
    <div className="mx-auto w-full max-w-[960px] p-4">
      <h2 className="m-0 text-base font-semibold">{t("flow.versions.title")}</h2>
      <ul className="m-0 mt-3 list-none divide-y divide-line rounded-[12px] border border-line p-0">
        {versions.map((v) => (
          <li key={`${v.runId}-${v.nodeId}`} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-sm">
            <span className="min-w-0">
              <span className="block truncate font-semibold">{v.title}</span>
              <span className="block text-xs text-ink-3">
                {when(v.at)}, {v.by}, {t("flow.runs.revision", { n: v.revision })}
              </span>
            </span>
            <span className="flex items-center gap-2">
              <Chip mono>{v.format}</Chip>
              {v.cutId ? (
                <a className="font-semibold text-signal-ink" href={`/video/${campaignId}`}>
                  {t("flow.versions.cut")}
                </a>
              ) : (
                <a className="font-semibold text-signal-ink" href={`/create/${campaignId}`}>
                  {t("flow.versions.version", { n: v.version ?? 0 })}
                </a>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
