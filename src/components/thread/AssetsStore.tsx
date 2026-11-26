"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { uploadAsset } from "@/lib/dam/upload-client";
import { api } from "../create/api";
import type { SpaceOption } from "../studio/SpacePage";
import { Button } from "../ui/Button";
import { useT } from "../ui/PrefsProvider";

// The Assets store of a brand space: its files, and a multipart upload straight to the object store, part by part,
// with its progress and a cancel. A failed or cancelled upload is aborted, so it leaves nothing behind.

interface Asset {
  id: string;
  name: string;
  contentType: string;
  size: number;
  status: string;
  createdAt: string;
  by: string;
}

function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function AssetsStore({ spaces }: { spaces: SpaceOption[] }) {
  const t = useT();
  const id = useId();
  const [slug, setSlug] = useState(spaces[0]?.slug ?? "");
  const [list, setList] = useState<Asset[] | null>(null);
  const [role, setRole] = useState("viewer");
  const [progress, setProgress] = useState<{ name: string; done: number } | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      const out = await api<{ assets: Asset[]; role: string }>(`/api/spaces/${slug}/assets`);
      setList(out.assets);
      setRole(out.role);
    } catch (e) {
      setList([]);
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }, [slug]);
  useEffect(() => {
    setList(null);
    void load();
  }, [load]);

  async function upload(file: File) {
    setNotice(null);
    abort.current = new AbortController();
    setProgress({ name: file.name, done: 0 });
    try {
      await uploadAsset(slug, file, { signal: abort.current.signal, onProgress: (done) => setProgress({ name: file.name, done }) });
      setNotice({ tone: "ok", text: t("assets.uploaded", { name: file.name }) });
    } catch (e) {
      setNotice({ tone: "bad", text: t("assets.failed", { name: file.name, error: (e as Error).message }) });
    } finally {
      setProgress(null);
      abort.current = null;
      if (input.current) input.current.value = "";
      void load();
    }
  }

  async function download(a: Asset) {
    try {
      const { url } = await api<{ url: string }>(`/api/dam/assets/${a.id}/url`);
      window.open(url, "_blank", "noopener");
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  const canUpload = role !== "viewer";
  return (
    <div className="mt-4 flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        {spaces.length > 1 && (
          <label className="flex flex-col gap-1 text-xs text-ink-2">
            {t("ask.space")}
            <select value={slug} onChange={(e) => setSlug(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-2 text-sm text-ink sm:h-9">
              {spaces.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {canUpload && (
          <div className="flex flex-col gap-1">
            <label htmlFor={`${id}-file`} className="text-xs text-ink-2">
              {t("assets.upload")}
            </label>
            <input
              ref={input}
              id={`${id}-file`}
              type="file"
              disabled={progress !== null}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void upload(f);
              }}
              className="min-h-11 text-sm file:mr-3 file:h-9 file:cursor-pointer file:rounded-lg file:border file:border-line-2 file:bg-panel-2 file:px-3 file:text-ink"
            />
          </div>
        )}
      </div>
      {progress && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-panel p-3.5">
          <label htmlFor={`${id}-progress`} className="min-w-0 flex-1 truncate text-sm">
            {t("assets.uploading", { name: progress.name })}
          </label>
          <progress id={`${id}-progress`} max={1} value={progress.done} className="h-2 w-40 accent-[var(--signal)]" />
          <span className="font-mono text-xs text-ink-2">{Math.round(progress.done * 100)}%</span>
          <Button size="sm" onClick={() => abort.current?.abort()}>
            {t("action.cancel")}
          </Button>
        </div>
      )}
      {notice && (
        <p role={notice.tone === "bad" ? "alert" : "status"} className={`m-0 text-[13px] ${notice.tone === "bad" ? "text-bad" : "text-ok"}`}>
          {notice.text}
        </p>
      )}
      {list === null ? (
        <p className="m-0 text-sm text-ink-2">{t("desk.loading")}</p>
      ) : list.length === 0 ? (
        <p className="m-0 text-sm text-ink-2">{t("assets.empty")}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-line">
          <table className="w-full border-collapse text-left text-[13px]">
            <caption className="sr-only">{t("assets.caption")}</caption>
            <thead className="bg-panel-2 text-xs text-ink-2">
              <tr>
                <th scope="col" className="px-3 py-2 font-semibold">
                  {t("assets.name")}
                </th>
                <th scope="col" className="px-3 py-2 font-semibold">
                  {t("assets.size")}
                </th>
                <th scope="col" className="hidden px-3 py-2 font-semibold sm:table-cell">
                  {t("assets.by")}
                </th>
                <th scope="col" className="px-3 py-2 font-semibold">
                  {t("assets.status")}
                </th>
                <th scope="col" className="px-3 py-2">
                  <span className="sr-only">{t("assets.actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((a) => (
                <tr key={a.id} className="border-t border-line">
                  <td className="max-w-[280px] truncate px-3 py-2">
                    {a.name}
                    <span className="block text-xs text-ink-3">{a.contentType}</span>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-xs">{bytes(a.size)}</td>
                  <td className="hidden px-3 py-2 sm:table-cell">{a.by}</td>
                  <td className="px-3 py-2">{a.status === "ready" ? t("assets.ready") : t("assets.pending")}</td>
                  <td className="px-3 py-2 text-right">
                    {a.status === "ready" && (
                      <Button size="sm" aria-label={t("assets.downloadOf", { name: a.name })} onClick={() => void download(a)} className="h-11 sm:h-8">
                        {t("assets.download")}
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
