"use client";

import { formatLabel } from "@/components/thread/labels";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";
import { ASPECTS, OUTPUT_TARGETS, PLACEMENTS, isModelKind, type FlowNode, type NodeConfig } from "@/lib/flow/graph";
import { KIND_COLOR, KIND_GLYPH, STATUS_TONE, usd, type FlowViewData } from "./types";

const FIELD = "mt-1 block w-full rounded-[10px] border border-line-2 bg-field px-3 py-2 text-sm text-ink disabled:opacity-60";
const LABEL = "mt-3 block text-xs font-semibold text-ink-2";

/** The selected node's settings by kind, its model and connector mode, and what its last run made: the prompt as it
 * left after DLP, the findings of a check, the version or cut an output wrote. */
export function FlowInspector({
  node,
  view,
  editable,
  onTitle,
  onConfig,
  onRemove,
}: {
  node: FlowNode;
  view: FlowViewData;
  editable: boolean;
  onTitle: (title: string) => void;
  onConfig: (patch: Partial<NodeConfig>) => void;
  onRemove: () => void;
}) {
  const t = useT();
  const c = node.config;
  const result = view.results[node.id] ?? null;
  const stale = !result || view.stale.includes(node.id);
  const model = view.models[node.id];
  const ruleKind = node.kind === "lock" ? "lock" : "rule";
  const rule = c.ruleId ? view.rules.find((r) => r.id === c.ruleId) : undefined;
  const master = node.kind === "lock" && rule?.assetIds[0] ? view.urls[rule.assetIds[0]] : undefined;
  const media = result?.media?.kind === "asset" ? view.urls[result.media.assetId] : undefined;
  const mediaUrl = result?.media?.kind === "url" ? result.media.url : media?.url;

  return (
    <div className="space-y-4 p-4">
      <div className="flex items-center gap-2">
        <span aria-hidden className="grid h-7 min-w-7 place-items-center rounded-md px-1 font-mono text-[11px] font-bold text-bg" style={{ background: KIND_COLOR[node.kind] }}>
          {KIND_GLYPH[node.kind]}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block font-mono text-[10px] uppercase tracking-wide text-ink-3">{t(`flow.kind.${node.kind}` as MessageKey)}</span>
          <span className="block truncate text-sm font-semibold">{node.title}</span>
        </span>
        {result && <Chip tone={STATUS_TONE[result.status]}>{t(`flow.status.${result.status}` as MessageKey)}</Chip>}
      </div>

      <div>
        <label className={LABEL} htmlFor="flow-node-title">
          {t("flow.field.title")}
        </label>
        <input id="flow-node-title" className={FIELD} value={node.title} maxLength={120} disabled={!editable} onChange={(e) => onTitle(e.target.value)} />

        {(node.kind === "text" || isModelKind(node.kind)) && (
          <>
            <label className={LABEL} htmlFor="flow-node-text">
              {t(node.kind === "text" ? "flow.field.copy" : "flow.field.brief")}
            </label>
            <textarea id="flow-node-text" rows={4} className={FIELD} value={c.text ?? ""} maxLength={4000} disabled={!editable} onChange={(e) => onConfig({ text: e.target.value })} />
          </>
        )}

        {node.kind === "text" && (
          <>
            <label className="mt-3 flex items-center gap-2 text-xs font-semibold text-ink-2" htmlFor="flow-node-write">
              <input id="flow-node-write" type="checkbox" checked={!!c.write} disabled={!editable} onChange={(e) => onConfig({ write: e.target.checked })} />
              {t("flow.field.write")}
            </label>
            <p className="m-0 mt-1 text-xs text-muted">{t(c.write ? "flow.field.writeNote" : "flow.field.asWritten")}</p>
            {c.write && <p className="m-0 mt-1 font-mono text-xs text-ink-2">{t("flow.result.estimate", { cost: usd(view.estimates[node.id] ?? 0) })}</p>}
          </>
        )}

        {isModelKind(node.kind) && (
          <>
            <label className={LABEL} htmlFor="flow-node-model">
              {t("flow.field.model")}
            </label>
            <select
              id="flow-node-model"
              className={FIELD}
              disabled={!editable}
              value={c.target ? `${c.target.connector}/${c.target.model}` : ""}
              onChange={(e) => {
                const [connector, ...rest] = e.target.value.split("/");
                onConfig({ target: e.target.value ? { connector: connector!, model: rest.join("/") } : null });
              }}
            >
              <option value="">{t("flow.field.modelRoute", { model: view.routes[node.kind] ? `${view.routes[node.kind]!.connector} ${view.routes[node.kind]!.model}` : t("flow.field.none") })}</option>
              {view.choices[node.kind].map((m) => (
                <option key={`${m.connector}/${m.model}`} value={`${m.connector}/${m.model}`}>
                  {m.label}, {m.price} USD / {m.unit}
                </option>
              ))}
            </select>
            {model && (
              <p className="m-0 mt-2 flex flex-wrap items-center gap-2 text-xs text-ink-2">
                <Chip tone={model.mode === "live" ? "signal" : model.mode === "refused" ? "bad" : "neutral"}>{t(`flow.mode.${model.mode}` as MessageKey)}</Chip>
                <span className="font-mono">{model.connector ? `${model.connector} ${model.model}` : ""}</span>
                {model.reason && <span className="w-full text-bad">{model.reason}</span>}
              </p>
            )}
            {node.kind === "video" && <p className="m-0 mt-2 text-xs text-muted">{t("flow.field.stillsNote")}</p>}
          </>
        )}

        {(node.kind === "image" || node.kind === "video" || node.kind === "compose") && (
          <>
            <label className={LABEL} htmlFor="flow-node-aspect">
              {t("flow.field.aspect")}
            </label>
            <select id="flow-node-aspect" className={FIELD} disabled={!editable} value={c.aspect ?? "4:5"} onChange={(e) => onConfig({ aspect: e.target.value as NodeConfig["aspect"] })}>
              {ASPECTS.map((a) => (
                <option key={a}>{a}</option>
              ))}
            </select>
          </>
        )}

        {(node.kind === "video" || node.kind === "music") && (
          <>
            <label className={LABEL} htmlFor="flow-node-duration">
              {t("flow.field.duration")}
            </label>
            <input
              id="flow-node-duration"
              type="number"
              min={1}
              max={60}
              className={FIELD}
              disabled={!editable}
              value={c.durationS ?? 8}
              onChange={(e) => onConfig({ durationS: Math.max(1, Math.min(60, Math.round(Number(e.target.value) || 1))) })}
            />
          </>
        )}

        {node.kind === "voice" && (
          <>
            <label className={LABEL} htmlFor="flow-node-voice">
              {t("flow.field.voice")}
            </label>
            <input id="flow-node-voice" className={FIELD} maxLength={60} disabled={!editable} value={c.voice ?? ""} onChange={(e) => onConfig({ voice: e.target.value })} />
          </>
        )}

        {(node.kind === "lock" || node.kind === "rule") && (
          <>
            <label className={LABEL} htmlFor="flow-node-rule">
              {t(node.kind === "lock" ? "flow.field.lock" : "flow.field.rule")}
            </label>
            <select id="flow-node-rule" className={FIELD} disabled={!editable} value={c.ruleId ?? ""} onChange={(e) => onConfig({ ruleId: e.target.value || undefined })}>
              <option value="">{t("flow.field.pick")}</option>
              {view.rules
                .filter((r) => (ruleKind === "lock" ? r.kind === "lock" : r.kind !== "lock"))
                .map((r) => (
                  <option key={r.id} value={r.id} disabled={r.status !== "active"}>
                    {r.title}
                    {r.status !== "active" ? ` (${r.status})` : ""}
                  </option>
                ))}
            </select>
            {rule && (
              <div className="mt-2 rounded-[10px] border border-line bg-panel-2 p-3 text-xs">
                <p className="m-0 whitespace-pre-wrap text-ink">{rule.text}</p>
                <p className="m-0 mt-1.5 text-ink-3">{t("flow.field.onViolation", { what: rule.onViolation })}</p>
              </div>
            )}
            {node.kind === "lock" && master && (
              <figure className="m-0 mt-2">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={master.url} alt={master.name} className="block max-h-32 w-full rounded-[10px] border border-line bg-stage object-contain p-2" />
                <figcaption className="mt-1 text-xs font-semibold text-bad">{t("flow.field.neverModel")}</figcaption>
              </figure>
            )}
          </>
        )}

        {node.kind === "compose" && (
          <>
            <label className={LABEL} htmlFor="flow-node-mode">
              {t("flow.field.compose")}
            </label>
            <select id="flow-node-mode" className={FIELD} disabled={!editable} value={c.mode ?? "image"} onChange={(e) => onConfig({ mode: e.target.value as "image" | "cut" })}>
              <option value="image">{t("flow.compose.image")}</option>
              <option value="cut">{t("flow.compose.cut")}</option>
            </select>
            {c.mode !== "cut" && (
              <>
                <label className={LABEL} htmlFor="flow-node-placement">
                  {t("flow.field.placement")}
                </label>
                <select id="flow-node-placement" className={FIELD} disabled={!editable} value={c.placement ?? "bottom-right"} onChange={(e) => onConfig({ placement: e.target.value as NodeConfig["placement"] })}>
                  {PLACEMENTS.map((p) => (
                    <option key={p} value={p}>
                      {t(`flow.placement.${p}` as MessageKey)}
                    </option>
                  ))}
                </select>
                <label className={LABEL} htmlFor="flow-node-background">
                  {t("flow.field.background")}
                </label>
                <select id="flow-node-background" className={FIELD} disabled={!editable} value={c.background ?? "auto"} onChange={(e) => onConfig({ background: e.target.value as NodeConfig["background"] })}>
                  {(["auto", "light", "dark"] as const).map((b) => (
                    <option key={b} value={b}>
                      {t(`flow.background.${b}` as MessageKey)}
                    </option>
                  ))}
                </select>
                <p className="m-0 mt-2 text-xs text-muted">{t("flow.field.lockPlacement")}</p>
              </>
            )}
            <p className="m-0 mt-2 text-xs text-muted">{t("flow.compose.note")}</p>
          </>
        )}

        {node.kind === "output" && (
          <>
            <label className={LABEL} htmlFor="flow-node-format">
              {t("flow.field.format")}
            </label>
            <select id="flow-node-format" className={FIELD} disabled={!editable} value={c.format ?? "social"} onChange={(e) => onConfig({ format: e.target.value as NodeConfig["format"] })}>
              {OUTPUT_TARGETS.map((f) => (
                <option key={f} value={f}>
                  {f === "cut" ? t("flow.output.cut") : formatLabel(t, f)}
                </option>
              ))}
            </select>
          </>
        )}

        {node.kind === "check" && <p className="m-0 mt-3 text-xs text-muted">{t("flow.check.note")}</p>}
      </div>

      <section aria-labelledby="flow-node-result" className="rounded-[12px] border border-line bg-panel-2 p-3 text-xs">
        <h3 id="flow-node-result" className="m-0 flex items-center justify-between text-xs font-semibold">
          {t("flow.result.title")}
          <span className="font-mono font-medium text-ink-2">
            {result && !stale ? t("flow.result.spent", { cost: usd(result.costUsd) }) : t("flow.result.estimate", { cost: usd(view.estimates[node.id] ?? 0) })}
          </span>
        </h3>
        {!result && <p className="m-0 mt-2 text-muted">{t("flow.result.none")}</p>}
        {result && (
          <div className="mt-2 space-y-2">
            {stale && <p className="m-0 text-warn">{t("flow.result.stale")}</p>}
            {result.reused && <p className="m-0 text-ink-3">{t("flow.result.reused")}</p>}
            {/* A check or an output passes on what it read: the connector line belongs to the node that made it. */}
            {result.connector && (isModelKind(node.kind) || node.kind === "compose") && (
              <p className="m-0 font-mono text-ink-2">
                {result.connector}
                {result.model ? ` ${result.model}` : ""}
                {result.mode ? `, ${t(`flow.mode.${result.mode}` as MessageKey)}` : ""}
              </p>
            )}
            {result.message && <p className="m-0 text-bad">{result.message}</p>}
            {mediaUrl && (!media || media.contentType.startsWith("image/")) && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={mediaUrl} alt={node.title} className="block max-h-48 w-full rounded-[10px] bg-stage object-contain" />
            )}
            {result.stills && result.stills.length > 0 && <p className="m-0 text-ink-2">{t("flow.result.stills", { count: result.stills.length })}</p>}
            {result.text && node.kind !== "text" && <p className="m-0 whitespace-pre-wrap text-ink">{result.text}</p>}
            {result.prompt && (
              <details>
                <summary className="cursor-pointer font-semibold text-ink-2">{t("flow.result.prompt")}</summary>
                <p className="m-0 mt-1 whitespace-pre-wrap font-mono text-[11px] text-ink-2">{result.prompt}</p>
              </details>
            )}
            {result.findings && result.findings.length > 0 && (
              <ul className="m-0 list-none space-y-1.5 p-0">
                {result.findings.map((f) => (
                  <li key={f.ruleId} className="flex items-start gap-2">
                    <Chip tone={f.outcome === "pass" ? "ok" : f.outcome === "block" ? "bad" : f.outcome === "warn" ? "warn" : "neutral"}>{t(`flow.finding.${f.outcome}` as MessageKey)}</Chip>
                    <span className="min-w-0 pt-1">
                      <span className="block font-semibold text-ink">{f.title}</span>
                      {f.detail && <span className="block text-ink-2">{f.detail}</span>}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {result.versionId && (
              <a className="block font-semibold text-signal-ink" href={`/create/${view.campaign.id}`}>
                {t("flow.result.version", { format: formatLabel(t, c.format ?? ""), version: result.version ?? 1 })}
              </a>
            )}
            {result.cutId && (
              <a className="block font-semibold text-signal-ink" href={`/video/${view.campaign.id}`}>
                {t("flow.result.cut")}
              </a>
            )}
          </div>
        )}
      </section>

      {editable && (
        <Button variant="quiet" size="sm" onClick={onRemove} className="text-bad">
          {t("flow.node.remove")}
        </Button>
      )}
    </div>
  );
}
