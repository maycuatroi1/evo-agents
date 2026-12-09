"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { McpLevel, McpSettings, McpTool } from "@/lib/mcp/model";
import type { ConnectionView } from "@/lib/mcp/store";
import { field, label, when } from "./shared";

// The MCP connections tab: the address assistants connect to, which tools are open and up to which data level, and
// every connection with a revoke for it and for all of a person's.

interface McpData {
  endpoint: string;
  tools: McpTool[];
  levels: McpLevel[];
  settings: McpSettings;
  connections: ConnectionView[];
}

export function McpTab() {
  const t = useT();
  const [data, setData] = useState<McpData | null>(null);
  const [tools, setTools] = useState<McpTool[]>([]);
  const [level, setLevel] = useState<McpLevel>("internal");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await api<McpData>("/api/access/mcp");
      setData(d);
      setTools(d.settings.tools);
      setLevel(d.settings.maxLevel);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function run(what: () => Promise<string>) {
    setBusy(true);
    setError("");
    setNote("");
    try {
      setNote(await what());
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const save = () =>
    run(async () => {
      await api("/api/access/mcp", { method: "PUT", body: { tools, maxLevel: level } });
      return t("acc.mcp.saved");
    });
  const revoke = (c: ConnectionView) => {
    if (!window.confirm(t("acc.mcp.revoke.confirm", { client: c.client, name: c.name }))) return;
    void run(async () => {
      await api(`/api/access/mcp/connections/${encodeURIComponent(c.id)}`, { method: "DELETE" });
      return t("acc.mcp.revoked.one");
    });
  };
  const revokeAll = (c: ConnectionView) => {
    if (!window.confirm(t("acc.mcp.revokeAll.confirm", { name: c.name }))) return;
    void run(async () => {
      const r = await api<{ revoked: number }>(`/api/access/mcp/members/${encodeURIComponent(c.login)}`, { method: "DELETE" });
      return t("acc.mcp.revoked.all", { count: r.revoked, name: c.name });
    });
  };

  const changed = data !== null && (level !== data.settings.maxLevel || tools.join() !== data.settings.tools.join());

  return (
    <div className="flex flex-col gap-4">
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      {note && (
        <p role="status" className="m-0 text-sm text-ok">
          {note}
        </p>
      )}
      <section aria-labelledby="acc-mcp-server" className="flex flex-col gap-3 rounded-[14px] border border-line bg-panel p-4">
        <h2 id="acc-mcp-server" className={label}>
          {t("acc.mcp.endpoint")}
        </h2>
        <input readOnly value={data?.endpoint ?? ""} aria-label={t("acc.mcp.endpoint")} className={`${field} font-mono`} onFocus={(e) => e.currentTarget.select()} />
        <p className="m-0 text-xs text-ink-3">{t("acc.mcp.endpointHint")}</p>
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className={`${label} mb-1`}>{t("acc.mcp.tools")}</legend>
          {(data?.tools ?? []).map((tool) => (
            <label key={tool} className="flex min-h-11 items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="h-4 w-4"
                checked={tools.includes(tool)}
                onChange={(e) => setTools((was) => (e.target.checked ? (data?.tools ?? []).filter((x) => x === tool || was.includes(x)) : was.filter((x) => x !== tool)))}
              />
              {t(`mcp.tool.${tool}`)}
            </label>
          ))}
        </fieldset>
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className={`${label} mb-1`}>{t("acc.mcp.level")}</legend>
          {(data?.levels ?? []).map((l) => (
            <label key={l} className="flex min-h-11 items-center gap-2 text-sm">
              <input type="radio" name="acc-mcp-level" className="h-4 w-4" checked={level === l} onChange={() => setLevel(l)} />
              {t(`mcp.level.${l}`)}
            </label>
          ))}
          <p className="m-0 text-xs text-ink-3">{t("acc.mcp.never")}</p>
        </fieldset>
        <div>
          <Button variant="primary" className="min-h-11" disabled={busy || !changed} onClick={() => void save()}>
            {t("acc.mcp.save")}
          </Button>
        </div>
      </section>
      <section aria-labelledby="acc-mcp-connections" className="flex flex-col gap-2">
        <h2 id="acc-mcp-connections" className={label}>
          {t("acc.mcp.connections")}
        </h2>
        <ul className="m-0 list-none overflow-hidden rounded-[14px] border border-line bg-panel p-0">
          {(data?.connections ?? []).map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2.5 last:border-b-0">
              <span className="min-w-0 flex-[1_1_220px] text-[13px]">
                <span className="block font-semibold">{c.name}</span>
                <span className="block text-xs text-ink-3">
                  {c.client}, {t("acc.mcp.since", { at: when(c.createdAt) })}, {c.lastUsedAt ? t("acc.mcp.used", { at: when(c.lastUsedAt) }) : t("acc.mcp.unused")}
                </span>
              </span>
              {c.revokedAt ? (
                <Chip tone="neutral">{t("acc.mcp.revokedAt", { at: when(c.revokedAt), by: c.revokedBy ?? "" })}</Chip>
              ) : (
                <>
                  <Chip tone="ok">{t("acc.mcp.live")}</Chip>
                  <Button variant="ghost" className="min-h-11" disabled={busy} onClick={() => revoke(c)}>
                    {t("acc.mcp.revoke")}
                  </Button>
                  <Button variant="ghost" className="min-h-11" disabled={busy} onClick={() => revokeAll(c)}>
                    {t("acc.mcp.revokeAll")}
                  </Button>
                </>
              )}
            </li>
          ))}
        </ul>
        {data && data.connections.length === 0 && <p className="m-0 text-sm text-ink-2">{t("acc.mcp.empty")}</p>}
      </section>
    </div>
  );
}
