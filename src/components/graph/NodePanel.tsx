"use client";

import { useEffect, useState } from "react";
import type { MessageKey } from "@/lib/i18n";
import type { NodeDetail } from "@/lib/kg/detail";
import type { ViewNode } from "@/lib/kg/explore";
import { Button, buttonClass } from "../ui/Button";
import { Chip } from "../ui/Chip";
import { useT } from "../ui/PrefsProvider";
import { KindMark, kindKeys } from "./kinds";

const ATTR_KEYS = new Set([
  "sop", "status", "createdBy", "createdAt", "notes", "format", "version", "note", "tier", "decision", "round",
  "signedBy", "term", "reason", "code", "standard", "value", "handle", "login", "slug", "members", "rights", "licence",
  "channels", "regions",
]);

type Ask = "idle" | "sending" | "sent" | "error";

type Load = { state: "loading" } | { state: "error" } | { state: "done"; node: NodeDetail };

/** The selected node: its type, label, brand space and attributes, its links (each opens that node), and the thread
 * it belongs to. A locked node shows that it exists and nothing of what it says. */
export function NodePanel({
  id,
  fallback,
  project,
  spaceNames,
  onSelect,
  onExplore,
  onClose,
}: {
  id: string;
  /** What the canvas already knows of it, shown while the panel reads the rest. */
  fallback: ViewNode | undefined;
  project: string;
  spaceNames: Map<string, string>;
  onSelect: (id: string) => void;
  onExplore: (id: string) => void;
  onClose: () => void;
}) {
  const t = useT();
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [ask, setAsk] = useState<Ask>("idle");

  useEffect(() => {
    const ctrl = new AbortController();
    setLoad({ state: "loading" });
    setAsk("idle");
    fetch(`/api/graph/node?${new URLSearchParams({ id, project })}`, { signal: ctrl.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(String(res.status));
        const body = (await res.json()) as { node: NodeDetail };
        setLoad({ state: "done", node: body.node });
      })
      .catch((e: unknown) => {
        if (!(e instanceof DOMException && e.name === "AbortError")) setLoad({ state: "error" });
      });
    return () => ctrl.abort();
  }, [id, project]);

  const node = load.state === "done" ? load.node : null;
  const kind = node?.kind ?? fallback?.kind;
  const locked = node?.locked ?? fallback?.locked ?? false;
  const space = node?.space ?? fallback?.space ?? null;
  const level = node?.level ?? fallback?.level ?? null;
  const kindLabel = kind ? t(kindKeys(kind).one) : "";
  async function requestAccess() {
    setAsk("sending");
    const res = await fetch("/api/graph/node/request", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, project }) }).catch(() => null);
    setAsk(res?.ok ? "sent" : "error");
  }

  const title = locked ? t("graph.locked.name", { kind: kindLabel }) : node?.name || fallback?.name || id;

  return (
    <aside aria-label={t("graph.panel.label")} className="flex h-full flex-col gap-4 overflow-y-auto border-l border-line bg-panel p-4">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="m-0 flex items-center gap-2 font-mono text-[11px] uppercase tracking-wide text-ink-3">
            {kind && <KindMark kind={kind} locked={locked} />}
            {kindLabel}
          </p>
          <h2 className="m-0 mt-1 break-words text-lg font-semibold">{title}</h2>
        </div>
        <Button variant="quiet" size="sm" onClick={onClose} aria-label={t("graph.panel.close")}>
          ×
        </Button>
      </div>
      <div className="flex flex-wrap gap-2">
        {level && (
          <Chip tone={locked ? "bad" : "neutral"} mono>
            {t("graph.panel.level", { level })}
          </Chip>
        )}
        <Chip>{space ? (spaceNames.get(space) ?? space) : t("graph.panel.enterprise")}</Chip>
      </div>

      {load.state === "loading" && (
        <p role="status" className="m-0 text-sm text-ink-3">
          {t("graph.panel.loading")}
        </p>
      )}
      {load.state === "error" && (
        <p role="alert" className="m-0 text-sm text-bad">
          {t("graph.panel.error")}
        </p>
      )}
      {locked && <p className="m-0 rounded-[10px] bg-bad-soft p-3 text-sm text-ink-2">{t("graph.panel.locked")}</p>}
      {locked && (
        <div className="flex flex-col gap-2">
          <Button size="sm" disabled={ask === "sending" || ask === "sent"} onClick={() => void requestAccess()}>
            {t("graph.panel.requestAccess")}
          </Button>
          {ask === "sent" && (
            <p role="status" className="m-0 text-sm text-ink-2">
              {t("graph.panel.requested")}
            </p>
          )}
          {ask === "error" && (
            <p role="alert" className="m-0 text-sm text-bad">
              {t("graph.panel.requestFailed")}
            </p>
          )}
        </div>
      )}

      {node && !locked && node.attrs.length > 0 && (
        <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-sm">
          {node.attrs.map((a) => (
            <div key={a.key} className="contents">
              <dt className="text-ink-3">{ATTR_KEYS.has(a.key) ? t(`graph.attr.${a.key}` as MessageKey) : a.key}</dt>
              <dd className="m-0 break-words text-ink">{a.value}</dd>
            </div>
          ))}
        </dl>
      )}

      {node && !locked && (
        <section>
          <h3 className="m-0 mb-2 font-mono text-[11px] uppercase tracking-wide text-ink-3">{t("graph.panel.links", { count: node.links.length })}</h3>
          {node.links.length === 0 ? (
            <p className="m-0 text-sm text-ink-3">{t("graph.panel.noLinks")}</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {node.links.map((l) => (
                <li key={`${l.dir}|${l.rel}|${l.id}`}>
                  <button
                    type="button"
                    onClick={() => onSelect(l.id)}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg border-0 bg-transparent px-2 py-1.5 text-left text-sm text-ink transition-colors duration-150 hover:bg-hover"
                  >
                    <span className="shrink-0 font-mono text-[11px] text-ink-3">
                      {l.dir === "out" ? "→" : "←"} {l.rel}
                    </span>
                    <KindMark kind={l.kind} />
                    <span className="min-w-0 truncate">{l.name}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <div className="mt-auto flex flex-wrap gap-2">
        {node?.useIn && (
          <a href={node.useIn} className={buttonClass("primary", "sm")}>
            {t("graph.panel.useIn")}
          </a>
        )}
        {node?.thread && (
          <a href={node.thread} className={buttonClass("primary", "sm")}>
            {t("graph.panel.openThread")}
          </a>
        )}
        <Button size="sm" onClick={() => onExplore(id)}>
          {t("graph.panel.expand")}
        </Button>
      </div>
    </aside>
  );
}
