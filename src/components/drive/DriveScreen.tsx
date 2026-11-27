"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { uploadAsset } from "@/lib/dam/upload-client";
import { CREDENTIAL_FIELDS, PROVIDERS, formatBytes, scopeLabel, type DriveProvider, type DriveScope, type PreviewKind } from "@/lib/drive/model";
import type { MessageKey } from "@/lib/i18n";
import { api } from "../create/api";
import type { SpaceOption } from "../studio/SpacePage";
import { Button, buttonClass } from "../ui/Button";
import { Chip, type ChipTone } from "../ui/Chip";
import { useT } from "../ui/PrefsProvider";

// The Drive of a brand space: folders of the space and of its campaigns, files with their versions and a preview of
// images, videos and PDFs, uploads in parts through the asset store, and the read-only imports of company drives.
// An import only reads its source; a copied file is read-only here.

interface Folder {
  id: string;
  name: string;
  parentId: string | null;
  campaignId: string | null;
  campaign: string | null;
  importId: string | null;
  files: number;
}

interface Import {
  id: string;
  provider: DriveProvider;
  name: string;
  scope: DriveScope;
  status: "connected" | "needs_sign_in" | "error";
  everyHours: number;
  lastSyncAt: string | null;
  lastError: string | null;
  items: number;
  folderId: string | null;
}

interface Tree {
  folders: Folder[];
  campaigns: { id: string; title: string }[];
  usedBytes: number;
  imports: Import[];
  role: string;
}

interface FileRow {
  id: string;
  name: string;
  source: string;
  readOnly: boolean;
  currentVersion: number;
  versions: number;
  externalPath: string | null;
  updatedAt: string;
  assetId: string;
  contentType: string;
  size: number | null;
}

interface FileDetail {
  file: FileRow & { folderId: string };
  versions: { version: number; assetId: string; size: number | null; contentType: string; note: string | null; restoredFrom: number | null; by: string | null; createdAt: string }[];
  preview: PreviewKind;
  role: string;
}

const RANK = ["viewer", "member", "team_lead", "creative_director", "cmo"];
const atLeast = (role: string, needed: string) => RANK.indexOf(role) >= RANK.indexOf(needed);

const INITIALS: Record<DriveProvider, string> = { sharepoint: "SP", gdrive: "GD", s3: "S3" };
const STATUS_TONE: Record<Import["status"], ChipTone> = { connected: "ok", needs_sign_in: "warn", error: "bad" };
const SCOPE_FIELDS: Record<DriveProvider, string[]> = {
  sharepoint: ["tenant", "siteId", "driveId", "path"],
  gdrive: ["folderId", "sharedDriveId"],
  s3: ["bucket", "prefix", "region", "endpoint"],
};

const extOf = (name: string) => (name.includes(".") ? name.split(".").pop()!.slice(0, 4).toUpperCase() : "FILE");
const when = (iso: string | null) => (iso ? new Date(iso).toISOString().slice(0, 16).replace("T", " ") : "");

/** Folders in tree order, each with its depth. */
function ordered(folders: Folder[]): (Folder & { depth: number })[] {
  const kids = new Map<string | null, Folder[]>();
  for (const f of folders) kids.set(f.parentId, [...(kids.get(f.parentId) ?? []), f]);
  const out: (Folder & { depth: number })[] = [];
  const walk = (parent: string | null, depth: number) => {
    for (const f of (kids.get(parent) ?? []).sort((a, b) => Number(!!a.importId) - Number(!!b.importId) || a.name.localeCompare(b.name))) {
      out.push({ ...f, depth });
      if (depth < 8) walk(f.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

export function DriveScreen({ spaces, admin }: { spaces: SpaceOption[]; admin: boolean }) {
  const t = useT();
  const [slug, setSlug] = useState(spaces[0]?.slug ?? "");
  const [tab, setTab] = useState<"files" | "imports">("files");
  const [tree, setTree] = useState<Tree | null>(null);
  const [folder, setFolder] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      const out = await api<Tree>(`/api/spaces/${slug}/drive`);
      setTree(out);
      setFolder((cur) => (cur && out.folders.some((f) => f.id === cur) ? cur : (ordered(out.folders)[0]?.id ?? null)));
    } catch (e) {
      setTree({ folders: [], campaigns: [], usedBytes: 0, imports: [], role: "viewer" });
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }, [slug]);
  useEffect(() => {
    setTree(null);
    setFolder(null);
    void load();
  }, [load]);

  const tabs: { id: "files" | "imports"; label: string }[] = [
    { id: "files", label: t("drv.files") },
    { id: "imports", label: t("drv.imports") },
  ];

  return (
    <div className="mt-2 flex flex-col gap-4">
      <p className="m-0 text-sm text-ink-2">{t("drv.lead")}</p>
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
        <div role="tablist" aria-label={t("drv.tabs")} className="flex gap-1 rounded-lg border border-line p-1">
          {tabs.map((x) => (
            <button
              key={x.id}
              id={`drv-tab-${x.id}`}
              role="tab"
              type="button"
              aria-selected={tab === x.id}
              aria-controls={`drv-panel-${x.id}`}
              onClick={() => setTab(x.id)}
              className={`h-11 cursor-pointer rounded-md border-0 px-4 text-[13px] font-semibold sm:h-8 ${tab === x.id ? "bg-signal-soft text-signal-ink" : "bg-transparent text-ink-2 hover:bg-hover"}`}
            >
              {x.label}
              {x.id === "imports" && tree && tree.imports.length > 0 && <span className="ml-1.5 font-mono text-[11px] text-ink-3">{tree.imports.length}</span>}
            </button>
          ))}
        </div>
        {tree && (
          <p className="m-0 ml-auto font-mono text-xs text-ink-2">
            {t("drv.storage")}: {formatBytes(tree.usedBytes)}
          </p>
        )}
      </div>
      {notice && (
        <p role={notice.tone === "bad" ? "alert" : "status"} className={`m-0 text-[13px] ${notice.tone === "bad" ? "text-bad" : "text-ok"}`}>
          {notice.text}
        </p>
      )}
      {tree === null ? (
        <p className="m-0 text-sm text-ink-2">{t("desk.loading")}</p>
      ) : tab === "files" ? (
        <div id="drv-panel-files" role="tabpanel" aria-labelledby="drv-tab-files">
          <FilesTab slug={slug} tree={tree} folder={folder} setFolder={setFolder} reload={load} />
        </div>
      ) : (
        <div id="drv-panel-imports" role="tabpanel" aria-labelledby="drv-tab-imports">
          <ImportsTab
            slug={slug}
            tree={tree}
            admin={admin}
            reload={load}
            openFolder={(id) => {
              setFolder(id);
              setTab("files");
            }}
          />
        </div>
      )}
    </div>
  );
}

function FilesTab({ slug, tree, folder, setFolder, reload }: { slug: string; tree: Tree; folder: string | null; setFolder: (id: string) => void; reload: () => Promise<void> }) {
  const t = useT();
  const id = useId();
  const [files, setFiles] = useState<FileRow[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ name: string; done: number } | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useMemo(() => ordered(tree.folders), [tree.folders]);
  const cur = tree.folders.find((f) => f.id === folder) ?? null;
  const canWrite = atLeast(tree.role, "member");

  const loadFiles = useCallback(async () => {
    if (!folder) return setFiles([]);
    try {
      setFiles((await api<{ files: FileRow[] }>(`/api/spaces/${slug}/drive/folders/${folder}`)).files);
    } catch (e) {
      setFiles([]);
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }, [slug, folder]);
  useEffect(() => {
    setFiles(null);
    setSel(null);
    void loadFiles();
  }, [loadFiles]);

  const path = useMemo(() => {
    const out: string[] = [];
    let f = cur;
    for (let i = 0; f && i < 10; i++) {
      out.unshift(f.name);
      f = tree.folders.find((x) => x.id === f!.parentId) ?? null;
    }
    if (cur?.campaign && out[0] !== cur.campaign) out.unshift(cur.campaign);
    return out.join(" / ");
  }, [cur, tree.folders]);

  async function upload(file: File) {
    if (!folder) return;
    setNotice(null);
    abort.current = new AbortController();
    setProgress({ name: file.name, done: 0 });
    try {
      const assetId = await uploadAsset(slug, file, { signal: abort.current.signal, onProgress: (done) => setProgress({ name: file.name, done }) });
      const out = await api<{ id: string }>(`/api/spaces/${slug}/drive/files`, { method: "POST", body: { folderId: folder, assetId } });
      setNotice({ tone: "ok", text: t("assets.uploaded", { name: file.name }) });
      setSel(out.id);
    } catch (e) {
      setNotice({ tone: "bad", text: t("assets.failed", { name: file.name, error: (e as Error).message }) });
    } finally {
      setProgress(null);
      abort.current = null;
      if (input.current) input.current.value = "";
      await Promise.all([loadFiles(), reload()]);
    }
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[240px_minmax(0,1fr)_340px]">
      <nav aria-label={t("drv.folders")} className="flex flex-col gap-3">
        <h2 className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">{t("drv.folders")}</h2>
        {list.length === 0 ? (
          <p className="m-0 text-xs text-ink-3">{t("drv.noFolders")}</p>
        ) : (
          <ul className="m-0 flex max-h-[220px] list-none flex-col gap-0.5 overflow-y-auto p-0 lg:max-h-none">
            {list.map((f) => (
              <li key={f.id}>
                <button
                  type="button"
                  aria-pressed={folder === f.id}
                  onClick={() => setFolder(f.id)}
                  style={{ paddingLeft: 8 + f.depth * 16 }}
                  className={`flex min-h-11 w-full cursor-pointer items-center justify-between gap-2 rounded-lg border-0 pr-2 text-left text-[13px] sm:min-h-9 ${
                    folder === f.id ? "bg-signal-soft font-semibold text-signal-ink" : "bg-transparent font-medium text-ink-2 hover:bg-hover"
                  }`}
                >
                  <span className="min-w-0 truncate">
                    {f.name}
                    {f.depth === 0 && f.campaign && f.campaign !== f.name && <span className="block truncate text-[11px] font-normal text-ink-3">{f.campaign}</span>}
                    {f.importId && <span className="block text-[11px] font-normal text-ink-3">{t("drv.readOnly")}</span>}
                  </span>
                  <span className="font-mono text-[11px] text-ink-3">{f.files}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {canWrite && <NewFolder slug={slug} tree={tree} parent={cur && !cur.importId ? cur : null} onMade={(fid) => void reload().then(() => setFolder(fid))} />}
      </nav>

      <section aria-label={path || t("drv.files")} className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <p className="m-0 min-w-0 flex-1 truncate text-[13px] font-semibold">{path || t("drv.pickFolder")}</p>
          {cur?.importId && <Chip tone="warn">{t("drv.readOnly")}</Chip>}
          {canWrite && cur && !cur.importId && (
            <>
              <input
                ref={input}
                id={`${id}-file`}
                type="file"
                className="sr-only"
                disabled={progress !== null}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void upload(f);
                }}
              />
              <label htmlFor={`${id}-file`} className={buttonClass("primary", "md", `h-11 sm:h-[38px] ${progress ? "pointer-events-none opacity-50" : ""}`)}>
                {t("drv.upload")}
              </label>
            </>
          )}
        </div>
        {progress && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-panel p-3.5">
            <label htmlFor={`${id}-progress`} className="min-w-0 flex-1 truncate text-sm">
              {t("drv.uploading", { name: progress.name })}
            </label>
            <progress id={`${id}-progress`} max={1} value={progress.done} className="h-2 w-40 accent-[var(--signal)]" />
            <span className="font-mono text-xs text-ink-2">{Math.round(progress.done * 100)}%</span>
            <Button size="sm" onClick={() => abort.current?.abort()}>
              {t("action.cancel")}
            </Button>
            <p className="m-0 w-full text-[11px] text-ink-3">{t("drv.largeNote")}</p>
          </div>
        )}
        {notice && (
          <p role={notice.tone === "bad" ? "alert" : "status"} className={`m-0 text-[13px] ${notice.tone === "bad" ? "text-bad" : "text-ok"}`}>
            {notice.text}
          </p>
        )}
        {!folder ? null : files === null ? (
          <p className="m-0 text-sm text-ink-2">{t("desk.loading")}</p>
        ) : files.length === 0 ? (
          <p className="m-0 rounded-xl border border-dashed border-line p-6 text-center text-sm text-ink-2">{t("drv.emptyFolder")}</p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-line">
            <table className="w-full border-collapse text-left text-[13px]">
              <caption className="sr-only">{t("drv.caption")}</caption>
              <thead className="bg-panel-2 text-xs text-ink-2">
                <tr>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {t("drv.c.name")}
                  </th>
                  <th scope="col" className="px-3 py-2 font-semibold">
                    {t("drv.c.size")}
                  </th>
                  <th scope="col" className="hidden px-3 py-2 font-semibold sm:table-cell">
                    {t("drv.c.ver")}
                  </th>
                  <th scope="col" className="hidden px-3 py-2 font-semibold md:table-cell">
                    {t("drv.c.source")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {files.map((f) => (
                  <tr key={f.id} className={`border-t border-line ${sel === f.id ? "bg-panel-2" : ""}`}>
                    <td className="max-w-[320px] px-3 py-1.5">
                      <button
                        type="button"
                        aria-pressed={sel === f.id}
                        aria-label={t("drv.open", { name: f.name })}
                        onClick={() => setSel(f.id)}
                        className="flex min-h-11 w-full min-w-0 cursor-pointer items-center gap-2.5 border-0 bg-transparent p-0 text-left text-ink sm:min-h-9"
                      >
                        <span aria-hidden className="w-11 shrink-0 rounded bg-panel-2 py-1 text-center font-mono text-[10px] text-ink-2">
                          {extOf(f.name)}
                        </span>
                        <span className="min-w-0 truncate">{f.name}</span>
                      </button>
                    </td>
                    <td className={`whitespace-nowrap px-3 py-1.5 font-mono text-xs ${(f.size ?? 0) >= 1024 ** 3 ? "text-warn" : "text-ink-2"}`}>{formatBytes(f.size)}</td>
                    <td className="hidden px-3 py-1.5 font-mono text-xs sm:table-cell">v{f.currentVersion}</td>
                    <td className="hidden px-3 py-1.5 md:table-cell">
                      <Chip tone={f.readOnly ? "warn" : f.source === "generated" ? "signal" : "neutral"}>{t(`drv.src.${f.source}` as MessageKey)}</Chip>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <aside aria-label={t("drv.versions")} className="min-w-0">
        {sel && <FilePane key={sel} slug={slug} id={sel} onChanged={loadFiles} onClose={() => setSel(null)} />}
      </aside>
    </div>
  );
}

function NewFolder({ slug, tree, parent, onMade }: { slug: string; tree: Tree; parent: Folder | null; onMade: (id: string) => void }) {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [inside, setInside] = useState(false);
  const [campaignId, setCampaignId] = useState("");
  const [error, setError] = useState<string | null>(null);
  if (!open) {
    return (
      <Button size="sm" onClick={() => setOpen(true)} className="h-11 self-start sm:h-8">
        {t("drv.newFolder")}
      </Button>
    );
  }
  return (
    <form
      className="flex flex-col gap-2 rounded-xl border border-line p-3"
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        api<{ id: string }>(`/api/spaces/${slug}/drive/folders`, {
          method: "POST",
          body: { name, parentId: inside && parent ? parent.id : null, campaignId: inside && parent ? null : campaignId || null },
        })
          .then((out) => {
            setOpen(false);
            setName("");
            onMade(out.id);
          })
          .catch((err: Error) => setError(err.message));
      }}
    >
      <label htmlFor={`${id}-n`} className="text-xs text-ink-2">
        {t("drv.folderName")}
      </label>
      <input id={`${id}-n`} value={name} onChange={(e) => setName(e.target.value)} maxLength={200} required className="h-11 rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-9" />
      {parent && (
        <label className="flex min-h-11 items-center gap-2 text-xs text-ink-2 sm:min-h-0">
          <input type="checkbox" checked={inside} onChange={(e) => setInside(e.target.checked)} className="h-4 w-4 accent-[var(--signal)]" />
          {t("drv.inside", { name: parent.name })}
        </label>
      )}
      {!(inside && parent) && (
        <label className="flex flex-col gap-1 text-xs text-ink-2">
          {t("drv.campaign")}
          <select value={campaignId} onChange={(e) => setCampaignId(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-9">
            <option value="">{t("drv.noCampaign")}</option>
            {tree.campaigns.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
      )}
      {error && (
        <p role="alert" className="m-0 text-xs text-bad">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" size="sm" disabled={!name.trim()} className="h-11 sm:h-8">
          {t("am.create")}
        </Button>
        <Button size="sm" variant="quiet" onClick={() => setOpen(false)} className="h-11 sm:h-8">
          {t("drv.cancel")}
        </Button>
      </div>
    </form>
  );
}

function FilePane({ slug, id, onChanged, onClose }: { slug: string; id: string; onChanged: () => Promise<void>; onClose: () => void }) {
  const t = useT();
  const fid = useId();
  const [d, setD] = useState<FileDetail | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const out = await api<FileDetail>(`/api/spaces/${slug}/drive/files/${id}`);
      setD(out);
      setUrl(out.preview === "none" ? null : (await api<{ url: string }>(`/api/dam/assets/${out.file.assetId}/url`)).url);
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }, [slug, id]);
  useEffect(() => {
    void load();
  }, [load]);

  async function download(assetId: string) {
    try {
      const { url: u } = await api<{ url: string }>(`/api/dam/assets/${assetId}/url`);
      window.open(u, "_blank", "noopener");
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  async function newVersion(file: File) {
    setNotice(null);
    setProgress(0);
    try {
      const assetId = await uploadAsset(slug, file, { onProgress: setProgress });
      await api(`/api/spaces/${slug}/drive/files/${id}/versions`, { method: "POST", body: { assetId, ...(note.trim() ? { note: note.trim() } : {}) } });
      setNote("");
      await Promise.all([load(), onChanged()]);
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    } finally {
      setProgress(null);
      if (input.current) input.current.value = "";
    }
  }

  async function restore(version: number) {
    setNotice(null);
    try {
      await api(`/api/spaces/${slug}/drive/files/${id}/restore`, { method: "POST", body: { version } });
      await Promise.all([load(), onChanged()]);
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  if (!d) {
    return notice ? (
      <p role="alert" className="m-0 text-[13px] text-bad">
        {notice.text}
      </p>
    ) : (
      <p className="m-0 text-sm text-ink-2">{t("desk.loading")}</p>
    );
  }
  const f = d.file;
  const canWrite = atLeast(d.role, "member") && !f.readOnly;
  return (
    <div className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-4">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="m-0 break-words text-[15px] font-semibold">{f.name}</h2>
          <p className="m-0 mt-0.5 text-xs text-ink-3">
            {extOf(f.name)}, {formatBytes(f.size)}, {t("drv.ofVersions", { n: f.currentVersion, total: d.versions.length })}, {t(`drv.src.${f.source}` as MessageKey)}
          </p>
        </div>
        <Button size="icon" variant="quiet" aria-label={t("am.close")} onClick={onClose} className="h-11 w-11 sm:h-9 sm:w-9">
          <span aria-hidden>×</span>
        </Button>
      </div>
      <div className="overflow-hidden rounded-lg border border-line bg-panel-2">
        {d.preview === "image" && url ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={url} alt={t("drv.previewOf", { name: f.name })} className="block max-h-[320px] w-full object-contain" />
        ) : d.preview === "video" && url ? (
          <video src={url} controls preload="metadata" aria-label={t("drv.previewOf", { name: f.name })} className="block max-h-[320px] w-full bg-black" />
        ) : d.preview === "pdf" && url ? (
          <iframe src={url} title={t("drv.previewOf", { name: f.name })} sandbox="" className="block h-[360px] w-full border-0 bg-white" />
        ) : (
          <p className="m-0 p-6 text-center text-xs text-ink-3">{t("drv.noPreview")}</p>
        )}
      </div>
      <Button size="sm" onClick={() => void download(f.assetId)} className="h-11 self-start sm:h-8">
        {t("drv.download")}
      </Button>
      {notice && (
        <p role={notice.tone === "bad" ? "alert" : "status"} className={`m-0 text-[13px] ${notice.tone === "bad" ? "text-bad" : "text-ok"}`}>
          {notice.text}
        </p>
      )}
      {f.readOnly && <p className="m-0 rounded-lg bg-warn-soft p-2.5 text-xs text-warn">{t("drv.roNote")}</p>}
      {f.externalPath && <p className="m-0 break-all font-mono text-[11px] text-ink-3">{f.externalPath}</p>}

      <section aria-labelledby={`${fid}-v`} className="flex flex-col gap-2">
        <h3 id={`${fid}-v`} className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">
          {t("drv.versions")}
        </h3>
        <ol className="m-0 flex list-none flex-col gap-2 p-0">
          {d.versions.map((v) => {
            const current = v.version === f.currentVersion;
            return (
              <li key={v.version} className={`flex items-start gap-3 rounded-lg border p-2.5 ${current ? "border-line-2" : "border-line"}`}>
                <span className="w-8 shrink-0 font-mono text-xs font-semibold">v{v.version}</span>
                <span className="min-w-0 flex-1 text-xs">
                  <span className="block break-words">{v.note ?? (v.restoredFrom ? t("drv.restored", { n: v.restoredFrom }) : formatBytes(v.size))}</span>
                  <span className="block text-ink-3">
                    {when(v.createdAt)}
                    {v.by ? `, ${v.by}` : ""}
                  </span>
                </span>
                {current ? (
                  <Chip tone="ok">{t("drv.current")}</Chip>
                ) : (
                  <span className="flex shrink-0 gap-1">
                    <Button size="sm" variant="quiet" onClick={() => void download(v.assetId)} className="h-11 sm:h-8">
                      {t("drv.download")}
                    </Button>
                    {canWrite && (
                      <Button size="sm" aria-label={t("drv.restoreOf", { n: v.version })} onClick={() => void restore(v.version)} className="h-11 sm:h-8">
                        {t("drv.restore")}
                      </Button>
                    )}
                  </span>
                )}
              </li>
            );
          })}
        </ol>
        {!f.readOnly && <p className="m-0 text-[11px] text-ink-3">{t("drv.restoreNote")}</p>}
      </section>

      {canWrite && (
        <section aria-labelledby={`${fid}-nv`} className="flex flex-col gap-2">
          <h3 id={`${fid}-nv`} className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">
            {t("drv.newVersion")}
          </h3>
          <label htmlFor={`${fid}-note`} className="text-xs text-ink-2">
            {t("drv.versionNote")}
          </label>
          <input id={`${fid}-note`} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} className="h-11 rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-9" />
          <input
            ref={input}
            id={`${fid}-file`}
            type="file"
            className="sr-only"
            disabled={progress !== null}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void newVersion(file);
            }}
          />
          <label htmlFor={`${fid}-file`} className={buttonClass("ghost", "sm", `h-11 self-start sm:h-8 ${progress !== null ? "pointer-events-none opacity-50" : ""}`)}>
            {progress !== null ? `${Math.round(progress * 100)}%` : t("drv.newVersion")}
          </label>
        </section>
      )}
    </div>
  );
}

function ImportsTab({ slug, tree, admin, reload, openFolder }: { slug: string; tree: Tree; admin: boolean; reload: () => Promise<void>; openFolder: (id: string) => void }) {
  const t = useT();
  const [busy, setBusy] = useState<string | null>(null);
  const [signIn, setSignIn] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const canRun = atLeast(tree.role, "team_lead");
  const folderName = (fid: string | null) => tree.folders.find((f) => f.id === fid)?.name ?? "";

  async function sync(imp: Import) {
    setBusy(imp.id);
    setNotice(null);
    try {
      const out = await api<{ added: number; updated: number; unchanged: number; skipped: unknown[]; failed: unknown[]; error: string | null }>(
        `/api/spaces/${slug}/drive/imports/${imp.id}/sync`,
        { method: "POST" },
      );
      const text = t("drv.synced", { added: out.added, updated: out.updated, unchanged: out.unchanged, skipped: out.skipped.length, failed: out.failed.length });
      setNotice(out.error ? { tone: "bad", text: `${text} ${out.error}` } : { tone: "ok", text });
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    } finally {
      setBusy(null);
      await reload();
    }
  }

  async function remove(imp: Import) {
    if (!window.confirm(t("drv.removeConfirm", { name: imp.name }))) return;
    try {
      await api(`/api/spaces/${slug}/drive/imports/${imp.id}`, { method: "DELETE" });
      await reload();
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="rounded-xl border border-line bg-panel p-4">
        <h2 className="m-0 text-[15px] font-semibold">{t("drv.roTitle")}</h2>
        <p className="m-0 mt-1 text-[13px] text-ink-2">{t("drv.roLead")}</p>
      </div>
      {notice && (
        <p role={notice.tone === "bad" ? "alert" : "status"} className={`m-0 text-[13px] ${notice.tone === "bad" ? "text-bad" : "text-ok"}`}>
          {notice.text}
        </p>
      )}
      {tree.imports.length === 0 && <p className="m-0 text-sm text-ink-2">{t("drv.noImports")}</p>}
      <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 md:grid-cols-2 xl:grid-cols-3">
        {tree.imports.map((imp) => (
          <li key={imp.id} className="flex flex-col gap-3 rounded-xl border border-line bg-panel p-4">
            <div className="flex items-start gap-3">
              <span aria-hidden className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-panel-2 font-mono text-xs font-semibold">
                {INITIALS[imp.provider]}
              </span>
              <div className="min-w-0 flex-1">
                <h3 className="m-0 truncate text-sm font-semibold">{imp.name}</h3>
                <p className="m-0 truncate text-xs text-ink-3">{t(`drv.src.${imp.provider}` as MessageKey)}</p>
              </div>
              <Chip tone={STATUS_TONE[imp.status]} dot>
                {t(`drv.st.${imp.status}` as MessageKey)}
              </Chip>
            </div>
            <dl className="m-0 grid grid-cols-[96px_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
              <dt className="text-ink-3">{t("drv.scope")}</dt>
              <dd className="m-0 break-all font-mono">{scopeLabel(imp.scope)}</dd>
              <dt className="text-ink-3">{t("drv.into")}</dt>
              <dd className="m-0">
                {imp.folderId ? (
                  <button type="button" onClick={() => openFolder(imp.folderId!)} className="cursor-pointer border-0 bg-transparent p-0 text-left text-signal-ink underline">
                    {folderName(imp.folderId)}
                  </button>
                ) : (
                  ""
                )}
              </dd>
              <dt className="text-ink-3">{t("drv.lastSync")}</dt>
              <dd className="m-0">
                {imp.lastSyncAt ? when(imp.lastSyncAt) : t("drv.never")}, {t("drv.every", { n: imp.everyHours })}
              </dd>
              <dt className="text-ink-3">{t("drv.items")}</dt>
              <dd className="m-0 font-mono">{imp.items}</dd>
            </dl>
            {imp.lastError && <p className="m-0 rounded-lg bg-bad-soft p-2 text-xs text-bad">{imp.lastError}</p>}
            <div className="flex flex-wrap gap-2">
              {canRun && imp.status !== "needs_sign_in" && (
                <Button size="sm" variant="primary" disabled={busy !== null} onClick={() => void sync(imp)} className="h-11 sm:h-8">
                  {busy === imp.id ? t("drv.syncing") : t("drv.syncNow")}
                </Button>
              )}
              {admin && (
                <Button size="sm" aria-expanded={signIn === imp.id} onClick={() => setSignIn(signIn === imp.id ? null : imp.id)} className="h-11 sm:h-8">
                  {t("drv.signIn")}
                </Button>
              )}
              {admin && (
                <Button size="sm" variant="quiet" onClick={() => void remove(imp)} className="h-11 sm:h-8">
                  {t("drv.remove")}
                </Button>
              )}
            </div>
            {signIn === imp.id && (
              <CredentialForm
                provider={imp.provider}
                onCancel={() => setSignIn(null)}
                onSave={async (credential) => {
                  await api(`/api/spaces/${slug}/drive/imports/${imp.id}/credential`, { method: "PUT", body: { credential } });
                  setSignIn(null);
                  await reload();
                }}
              />
            )}
          </li>
        ))}
      </ul>
      {admin ? (
        adding ? (
          <AddImport
            slug={slug}
            onCancel={() => setAdding(false)}
            onMade={async () => {
              setAdding(false);
              await reload();
            }}
          />
        ) : (
          <Button onClick={() => setAdding(true)} className="h-11 self-start sm:h-[38px]">
            {t("drv.addImport")}
          </Button>
        )
      ) : (
        <p className="m-0 text-xs text-ink-3">{t("drv.adminOnly")}</p>
      )}
    </div>
  );
}

const fieldClass = "h-11 w-full rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-9";

function CredentialFields({ provider, value, onChange }: { provider: DriveProvider; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const t = useT();
  return (
    <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
      <legend className="mb-1 text-xs font-semibold text-ink-2">{t("drv.credential")}</legend>
      {CREDENTIAL_FIELDS[provider].map((k) => (
        <label key={k} className="flex flex-col gap-1 text-xs text-ink-2">
          {t(`drv.f.${k}` as MessageKey)}
          <input
            type={/secret|token/i.test(k) ? "password" : "text"}
            autoComplete="off"
            spellCheck={false}
            required
            value={value[k] ?? ""}
            onChange={(e) => onChange({ ...value, [k]: e.target.value })}
            className={fieldClass}
          />
        </label>
      ))}
      <p className="m-0 text-[11px] text-ink-3">{t("drv.credNote")}</p>
    </fieldset>
  );
}

function CredentialForm({ provider, onSave, onCancel }: { provider: DriveProvider; onSave: (c: Record<string, string>) => Promise<void>; onCancel: () => void }) {
  const t = useT();
  const [cred, setCred] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  return (
    <form
      className="flex flex-col gap-2 rounded-lg border border-line p-3"
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        onSave(cred).catch((err: Error) => setError(err.message));
      }}
    >
      <CredentialFields provider={provider} value={cred} onChange={setCred} />
      {error && (
        <p role="alert" className="m-0 text-xs text-bad">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" size="sm" className="h-11 sm:h-8">
          {t("drv.save")}
        </Button>
        <Button size="sm" variant="quiet" onClick={onCancel} className="h-11 sm:h-8">
          {t("drv.cancel")}
        </Button>
      </div>
    </form>
  );
}

function AddImport({ slug, onMade, onCancel }: { slug: string; onMade: () => Promise<void>; onCancel: () => void }) {
  const t = useT();
  const [provider, setProvider] = useState<DriveProvider>("sharepoint");
  const [name, setName] = useState("");
  const [scope, setScope] = useState<Record<string, string>>({});
  const [cred, setCred] = useState<Record<string, string>>({});
  const [everyHours, setEveryHours] = useState(24);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="flex max-w-[560px] flex-col gap-3 rounded-xl border border-line bg-panel p-4"
      onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        setBusy(true);
        api(`/api/spaces/${slug}/drive/imports`, { method: "POST", body: { provider, name, scope, credential: cred, everyHours } })
          .then(() => {
            setCred({});
            return onMade();
          })
          .catch((err: Error) => setError(err.message))
          .finally(() => setBusy(false));
      }}
    >
      <h2 className="m-0 text-[15px] font-semibold">{t("drv.addImport")}</h2>
      <label className="flex flex-col gap-1 text-xs text-ink-2">
        {t("drv.provider")}
        <select
          value={provider}
          onChange={(e) => {
            setProvider(e.target.value as DriveProvider);
            setScope({});
            setCred({});
          }}
          className={fieldClass}
        >
          {PROVIDERS.map((p) => (
            <option key={p} value={p}>
              {t(`drv.src.${p}` as MessageKey)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-xs text-ink-2">
        {t("drv.name")}
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required className={fieldClass} />
      </label>
      <fieldset className="m-0 grid grid-cols-1 gap-2 border-0 p-0 sm:grid-cols-2">
        <legend className="mb-1 text-xs font-semibold text-ink-2">{t("drv.scope")}</legend>
        {SCOPE_FIELDS[provider].map((k) => (
          <label key={k} className="flex flex-col gap-1 text-xs text-ink-2">
            {t(`drv.f.${k}` as MessageKey)}
            <input value={scope[k] ?? ""} onChange={(e) => setScope({ ...scope, [k]: e.target.value })} spellCheck={false} className={fieldClass} />
          </label>
        ))}
      </fieldset>
      <CredentialFields provider={provider} value={cred} onChange={setCred} />
      <label className="flex flex-col gap-1 text-xs text-ink-2">
        {t("drv.everyHours")}
        <input type="number" min={1} max={168} value={everyHours} onChange={(e) => setEveryHours(Math.max(1, Math.min(168, Number(e.target.value) || 24)))} className={`${fieldClass} max-w-[120px]`} />
      </label>
      {error && (
        <p role="alert" className="m-0 text-xs text-bad">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={busy || !name.trim()} className="h-11 sm:h-[38px]">
          {t("drv.save")}
        </Button>
        <Button variant="quiet" onClick={onCancel} className="h-11 sm:h-[38px]">
          {t("drv.cancel")}
        </Button>
      </div>
    </form>
  );
}
