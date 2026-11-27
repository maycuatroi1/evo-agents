"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { CHANNELS, filterCatalog, rightsCounts, rightsState, type CatalogAsset, type Provenance, type RightsFilter, type RightsState } from "@/lib/assets/rights";
import { uploadAsset } from "@/lib/dam/upload-client";
import type { MessageKey } from "@/lib/i18n";
import { api } from "../create/api";
import type { SpaceOption } from "../studio/SpacePage";
import { Button, buttonClass } from "../ui/Button";
import { Chip, ToggleChip, type ChipTone } from "../ui/Chip";
import { useT } from "../ui/PrefsProvider";

// The Assets board of a brand space: its catalog with collections, tags and search, the usage rights of each asset
// (licence, expiry, channels, regions), where it came from and where it is used, and bulk actions on a selection.
// An asset whose rights ran out is marked here; the server refuses it in a flow, a new version or a brand lock.

interface Collection {
  id: string;
  name: string;
  count: number;
}

interface Catalog {
  assets: CatalogAsset[];
  collections: Collection[];
  tags: { tag: string; count: number }[];
  role: string;
}

interface Detail {
  asset: CatalogAsset & { rightsSetBy: string | null; rightsSetAt: string | null; provenance: Provenance | null; createdByName: string };
  approver: { name: string; tier: string; at: string } | null;
  usage: { campaignId: string; title: string; versions: number; placements: number }[];
  role: string;
}

const RANK = ["viewer", "member", "team_lead", "creative_director", "cmo"];
const atLeast = (role: string, needed: string) => RANK.indexOf(role) >= RANK.indexOf(needed);

const TONE: Record<RightsState, ChipTone> = { ok: "ok", soon: "warn", expired: "bad", none: "bad" };
const FILTERS: RightsFilter[] = ["all", "soon", "expired", "none"];

const kindOf = (a: { contentType: string; name: string }) => {
  const ext = a.name.includes(".") ? a.name.split(".").pop()! : "";
  return (ext || a.contentType.split("/").pop() || "file").slice(0, 5).toUpperCase();
};

// A tile colour per kind, from the design's palette, so the grid reads without loading every image.
const TILES = ["#1C3B4A", "#3E7C86", "#6E5AA8", "#2F8A7C", "#8C6A4E", "#3A2E26", "#10302E", "#2A2440", "#5A7D9A"];
function tile(id: string): string {
  let h = 0;
  for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return `linear-gradient(160deg, ${TILES[h % TILES.length]}, ${TILES[(h + 3) % TILES.length]})`;
}

const day = (iso: string | Date | null) => (iso ? new Date(iso).toISOString().slice(0, 10) : "");

export function AssetsScreen({ spaces }: { spaces: SpaceOption[] }) {
  const t = useT();
  const id = useId();
  const [slug, setSlug] = useState(spaces[0]?.slug ?? "");
  const [cat, setCat] = useState<Catalog | null>(null);
  const [q, setQ] = useState("");
  const [rights, setRights] = useState<RightsFilter>("all");
  const [coll, setColl] = useState<string | "needs" | null>(null);
  const [tag, setTag] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [sel, setSel] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [progress, setProgress] = useState<{ name: string; done: number } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    if (!slug) return;
    try {
      setCat(await api<Catalog>(`/api/spaces/${slug}/assets/catalog`));
    } catch (e) {
      setCat({ assets: [], collections: [], tags: [], role: "viewer" });
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }, [slug]);
  useEffect(() => {
    setCat(null);
    setSel(null);
    setPicked(new Set());
    void load();
  }, [load]);

  const shown = useMemo(
    () => (cat ? filterCatalog(cat.assets, { q, rights, collection: coll && coll !== "needs" ? coll : null, tag, needs: coll === "needs" }) : []),
    [cat, q, rights, coll, tag],
  );
  const counts = useMemo(() => rightsCounts(cat?.assets ?? []), [cat]);
  const role = cat?.role ?? "viewer";
  const canEdit = atLeast(role, "member");

  const exportHref = useMemo(() => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (rights !== "all") p.set("rights", rights);
    if (coll === "needs") p.set("needs", "1");
    else if (coll) p.set("collection", coll);
    if (tag) p.set("tag", tag);
    return `/api/spaces/${slug}/assets/catalog/export${p.size ? `?${p}` : ""}`;
  }, [slug, q, rights, coll, tag]);

  async function bulk(action: Record<string, unknown>) {
    setNotice(null);
    try {
      const out = await api<{ changed: number }>(`/api/spaces/${slug}/assets/bulk`, { method: "POST", body: { ids: [...picked], action } });
      setNotice({ tone: "ok", text: t("am.bulk.done", { n: out.changed }) });
      await load();
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  async function upload(file: File) {
    setNotice(null);
    abort.current = new AbortController();
    setProgress({ name: file.name, done: 0 });
    try {
      const assetId = await uploadAsset(slug, file, { signal: abort.current.signal, onProgress: (done) => setProgress({ name: file.name, done }) });
      setNotice({ tone: "ok", text: t("assets.uploaded", { name: file.name }) });
      setSel(assetId);
    } catch (e) {
      setNotice({ tone: "bad", text: t("assets.failed", { name: file.name, error: (e as Error).message }) });
    } finally {
      setProgress(null);
      abort.current = null;
      if (fileInput.current) fileInput.current.value = "";
      void load();
    }
  }

  async function newCollection(name: string) {
    try {
      await api(`/api/spaces/${slug}/assets/collections`, { method: "POST", body: { name } });
      await load();
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  async function dropCollection(c: Collection) {
    try {
      await api(`/api/spaces/${slug}/assets/collections/${c.id}`, { method: "DELETE" });
      if (coll === c.id) setColl(null);
      await load();
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
    }
  }

  const toggle = (aid: string) =>
    setPicked((cur) => {
      const next = new Set(cur);
      if (next.has(aid)) next.delete(aid);
      else next.add(aid);
      return next;
    });
  const allPicked = shown.length > 0 && shown.every((a) => picked.has(a.id));

  return (
    <div className="mt-2 flex flex-col gap-4">
      <p className="m-0 text-sm text-ink-2">{t("am.lead")}</p>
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
        {cat && (
          <p className="m-0 font-mono text-xs text-ink-2" aria-live="polite">
            {t("am.counts", { total: counts.total, soon: counts.soon, needs: counts.needs })}
          </p>
        )}
        <div className="ml-auto flex flex-wrap gap-2">
          {canEdit && (
            <>
              <input
                ref={fileInput}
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
                {t("assets.upload")}
              </label>
            </>
          )}
          <a href={exportHref} className={buttonClass("ghost", "md", "h-11 sm:h-[38px]")} download>
            {t("am.export")}
          </a>
        </div>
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
      {cat === null ? (
        <p className="m-0 text-sm text-ink-2">{t("desk.loading")}</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[220px_minmax(0,1fr)_360px]">
          <nav aria-label={t("am.collections")} className="flex flex-col gap-4">
            <section>
              <h2 className="m-0 mb-2 text-xs font-semibold uppercase tracking-wide text-ink-3">{t("am.collections")}</h2>
              <ul className="m-0 flex list-none gap-1 overflow-x-auto p-0 lg:flex-col lg:overflow-visible">
                <CollItem label={t("am.all")} count={cat.assets.length} pressed={coll === null} onPick={() => setColl(null)} />
                {cat.collections.map((c) => (
                  <CollItem
                    key={c.id}
                    label={c.name}
                    count={c.count}
                    pressed={coll === c.id}
                    onPick={() => setColl(c.id)}
                    onDelete={atLeast(role, "team_lead") ? () => void dropCollection(c) : undefined}
                    deleteLabel={t("am.deleteCollection", { name: c.name })}
                  />
                ))}
                <CollItem label={t("am.needs")} count={counts.needs} pressed={coll === "needs"} onPick={() => setColl("needs")} warn />
              </ul>
              {canEdit && <NewCollection onCreate={newCollection} />}
            </section>
            <section>
              <h2 className="m-0 mb-2 text-xs font-semibold uppercase tracking-wide text-ink-3">{t("am.tags")}</h2>
              {cat.tags.length === 0 ? (
                <p className="m-0 text-xs text-ink-3">{t("am.noTags")}</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {cat.tags.slice(0, 40).map((g) => (
                    <ToggleChip key={g.tag} pressed={tag === g.tag} onClick={() => setTag(tag === g.tag ? null : g.tag)} className="h-11 sm:h-[30px]">
                      #{g.tag} <span className="font-mono text-[11px] text-ink-3">{g.count}</span>
                    </ToggleChip>
                  ))}
                </div>
              )}
            </section>
          </nav>

          <section aria-label={t("page.assets")} className="flex min-w-0 flex-col gap-3">
            <label htmlFor={`${id}-q`} className="sr-only">
              {t("am.search")}
            </label>
            <input
              id={`${id}-q`}
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={t("am.search")}
              className="h-11 w-full rounded-lg border border-line bg-field px-3 text-sm text-ink sm:h-10"
            />
            <div role="group" aria-label={t("am.filter")} className="flex flex-wrap gap-1.5">
              {FILTERS.map((f) => (
                <ToggleChip key={f} pressed={rights === f} onClick={() => setRights(f)} className="h-11 sm:h-[34px]">
                  {t(`am.f.${f}` as MessageKey)}
                  {f !== "all" && <span className="ml-1.5 font-mono text-[11px] text-ink-3">{counts[f]}</span>}
                </ToggleChip>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs text-ink-2">
              {canEdit && (
                <label className="inline-flex min-h-11 items-center gap-2 sm:min-h-0">
                  <input
                    type="checkbox"
                    checked={allPicked}
                    onChange={() => setPicked(allPicked ? new Set() : new Set(shown.map((a) => a.id)))}
                    className="h-4 w-4 accent-[var(--signal)]"
                  />
                  {t("am.selectAll")}
                </label>
              )}
              <span aria-live="polite">{t("am.shown", { n: shown.length })}</span>
            </div>
            {canEdit && picked.size > 0 && (
              <BulkBar
                n={picked.size}
                collections={cat.collections}
                canRights={atLeast(role, "team_lead")}
                onAction={(a) => void bulk(a)}
                onClear={() => setPicked(new Set())}
              />
            )}
            {shown.length === 0 ? (
              <p className="m-0 rounded-xl border border-dashed border-line p-6 text-center text-sm text-ink-2">{t("am.empty")}</p>
            ) : (
              <ul className="m-0 grid list-none grid-cols-2 gap-3 p-0 sm:grid-cols-3 xl:grid-cols-4">
                {shown.map((a) => {
                  const state = rightsState(a);
                  return (
                    <li key={a.id} className={`relative flex flex-col overflow-hidden rounded-xl border ${sel === a.id ? "border-signal bg-panel-2" : "border-line bg-panel"}`}>
                      <button type="button" aria-pressed={sel === a.id} onClick={() => setSel(a.id)} className="flex cursor-pointer flex-col gap-2 border-0 bg-transparent p-0 text-left text-ink">
                        <span aria-hidden className="flex aspect-[4/3] items-end p-2" style={{ background: tile(a.id) }}>
                          <span className="rounded bg-black/40 px-1.5 py-0.5 font-mono text-[10px] text-white">{kindOf(a)}</span>
                        </span>
                        <span className="flex min-w-0 flex-col gap-1.5 px-2.5 pb-2.5">
                          <span className="truncate text-[13px] font-medium">{a.name}</span>
                          <span className="flex flex-wrap items-center gap-1.5">
                            <Chip tone={TONE[state]} dot>
                              {t(`am.r.${state}` as MessageKey)}
                            </Chip>
                            <span className="text-[11px] text-ink-3">{t(`am.o.${a.origin}` as MessageKey)}</span>
                            {a.locked && <span className="text-[11px] text-signal-ink">{t("am.locked")}</span>}
                          </span>
                        </span>
                      </button>
                      {canEdit && (
                        <label className="absolute left-1.5 top-1.5 flex h-11 w-11 items-start justify-start p-1 sm:h-8 sm:w-8">
                          <span className="sr-only">{t("am.select", { name: a.name })}</span>
                          <input type="checkbox" checked={picked.has(a.id)} onChange={() => toggle(a.id)} className="h-5 w-5 accent-[var(--signal)]" />
                        </label>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <aside aria-label={t("am.rights")} className="min-w-0">
            {sel ? (
              <AssetPane key={sel} slug={slug} id={sel} onChanged={load} onClose={() => setSel(null)} />
            ) : (
              <p className="m-0 rounded-xl border border-dashed border-line p-6 text-sm text-ink-2">{t("am.pick")}</p>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}

function CollItem({
  label,
  count,
  pressed,
  onPick,
  onDelete,
  deleteLabel,
  warn = false,
}: {
  label: string;
  count: number;
  pressed: boolean;
  onPick: () => void;
  onDelete?: () => void;
  deleteLabel?: string;
  warn?: boolean;
}) {
  return (
    <li className="flex shrink-0 items-center">
      <button
        type="button"
        aria-pressed={pressed}
        onClick={onPick}
        className={`flex min-h-11 flex-1 cursor-pointer items-center justify-between gap-3 rounded-lg border-0 px-2.5 text-left text-[13px] sm:min-h-9 ${
          pressed ? "bg-signal-soft font-semibold text-signal-ink" : "bg-transparent font-medium text-ink-2 hover:bg-hover"
        }`}
      >
        <span className="truncate">{label}</span>
        <span className={`font-mono text-[11px] ${warn && count > 0 ? "text-warn" : "text-ink-3"}`}>{count}</span>
      </button>
      {onDelete && (
        <button type="button" aria-label={deleteLabel} onClick={onDelete} className="h-11 w-9 cursor-pointer border-0 bg-transparent text-ink-3 hover:text-bad sm:h-9">
          <span aria-hidden>×</span>
        </button>
      )}
    </li>
  );
}

function NewCollection({ onCreate }: { onCreate: (name: string) => Promise<void> }) {
  const t = useT();
  const id = useId();
  const [name, setName] = useState("");
  return (
    <form
      className="mt-2 flex gap-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        if (!name.trim()) return;
        void onCreate(name.trim()).then(() => setName(""));
      }}
    >
      <label htmlFor={`${id}-c`} className="sr-only">
        {t("am.collectionName")}
      </label>
      <input
        id={`${id}-c`}
        value={name}
        onChange={(e) => setName(e.target.value)}
        maxLength={80}
        placeholder={t("am.newCollection")}
        className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-9"
      />
      <Button size="sm" type="submit" className="h-11 sm:h-9" disabled={!name.trim()}>
        {t("am.create")}
      </Button>
    </form>
  );
}

function BulkBar({
  n,
  collections,
  canRights,
  onAction,
  onClear,
}: {
  n: number;
  collections: Collection[];
  canRights: boolean;
  onAction: (a: Record<string, unknown>) => void;
  onClear: () => void;
}) {
  const t = useT();
  const id = useId();
  const [tagName, setTagName] = useState("");
  const [collId, setCollId] = useState(collections[0]?.id ?? "");
  const [rightsOpen, setRightsOpen] = useState(false);
  return (
    <div role="region" aria-label={t("am.selected", { n })} className="flex flex-col gap-3 rounded-xl border border-signal bg-signal-soft/40 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-[13px]">{t("am.selected", { n })}</strong>
        <Button size="sm" variant="quiet" onClick={onClear} className="h-11 sm:h-8">
          {t("am.clear")}
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={`${id}-tag`} className="sr-only">
          {t("am.bulk.tagName")}
        </label>
        <input
          id={`${id}-tag`}
          value={tagName}
          onChange={(e) => setTagName(e.target.value)}
          placeholder={t("am.bulk.tagName")}
          maxLength={40}
          className="h-11 w-32 rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-8"
        />
        <Button size="sm" disabled={!tagName.trim()} onClick={() => onAction({ kind: "tag", tag: tagName })} className="h-11 sm:h-8">
          {t("am.bulk.tag")}
        </Button>
        <Button size="sm" variant="quiet" disabled={!tagName.trim()} onClick={() => onAction({ kind: "untag", tag: tagName })} className="h-11 sm:h-8">
          {t("am.bulk.untag")}
        </Button>
        {collections.length > 0 && (
          <>
            <label htmlFor={`${id}-coll`} className="sr-only">
              {t("am.collections")}
            </label>
            <select id={`${id}-coll`} value={collId} onChange={(e) => setCollId(e.target.value)} className="h-11 max-w-[160px] rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-8">
              {collections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
            <Button size="sm" disabled={!collId} onClick={() => onAction({ kind: "collect", collectionId: collId })} className="h-11 sm:h-8">
              {t("am.bulk.collect")}
            </Button>
            <Button size="sm" variant="quiet" disabled={!collId} onClick={() => onAction({ kind: "uncollect", collectionId: collId })} className="h-11 sm:h-8">
              {t("am.bulk.uncollect")}
            </Button>
          </>
        )}
        {canRights && (
          <Button size="sm" aria-expanded={rightsOpen} onClick={() => setRightsOpen((o) => !o)} className="h-11 sm:h-8">
            {t("am.bulk.rights")}
          </Button>
        )}
      </div>
      {rightsOpen && (
        <RightsForm
          initial={null}
          onCancel={() => setRightsOpen(false)}
          onSave={async (rights) => {
            onAction({ kind: "rights", rights });
            setRightsOpen(false);
          }}
        />
      )}
    </div>
  );
}

interface RightsInput {
  licence: string;
  expiresAt: string;
  channels: string[];
  regions: string[];
}

function RightsForm({ initial, onSave, onCancel }: { initial: RightsInput | null; onSave: (r: RightsInput) => Promise<void>; onCancel: () => void }) {
  const t = useT();
  const id = useId();
  const [licence, setLicence] = useState(initial?.licence ?? "");
  const [expiresAt, setExpiresAt] = useState(initial?.expiresAt ?? "");
  const [channels, setChannels] = useState<string[]>(initial?.channels ?? []);
  const [regions, setRegions] = useState((initial?.regions ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const field = "h-11 w-full rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-9";
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        setBusy(true);
        void onSave({ licence, expiresAt, channels, regions: regions.split(",").map((r) => r.trim()).filter(Boolean) }).finally(() => setBusy(false));
      }}
    >
      <label className="flex flex-col gap-1 text-xs text-ink-2">
        {t("am.licence")}
        <input value={licence} onChange={(e) => setLicence(e.target.value)} maxLength={200} className={field} />
      </label>
      <label className="flex flex-col gap-1 text-xs text-ink-2">
        {t("am.expiry")}
        <input type="date" value={expiresAt} onChange={(e) => setExpiresAt(e.target.value)} className={field} />
        <span className="text-[11px] text-ink-3">{t("am.perpetual")}</span>
      </label>
      <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
        <legend className="mb-1 text-xs text-ink-2">{t("am.channels")}</legend>
        <div className="flex flex-wrap gap-1.5">
          {CHANNELS.map((c) => (
            <ToggleChip
              key={c}
              pressed={channels.includes(c)}
              onClick={() => setChannels((cur) => (cur.includes(c) ? cur.filter((x) => x !== c) : [...cur, c]))}
              className="h-11 sm:h-[30px]"
            >
              {t(`am.ch.${c}` as MessageKey)}
            </ToggleChip>
          ))}
        </div>
      </fieldset>
      <label htmlFor={`${id}-reg`} className="flex flex-col gap-1 text-xs text-ink-2">
        {t("am.regions")}
        <input id={`${id}-reg`} value={regions} onChange={(e) => setRegions(e.target.value)} className={field} aria-describedby={`${id}-reg-hint`} />
        <span id={`${id}-reg-hint`} className="text-[11px] text-ink-3">
          {t("am.regionsHint")}
        </span>
      </label>
      <div className="flex gap-2">
        <Button type="submit" variant="primary" size="sm" disabled={busy} className="h-11 sm:h-8">
          {t("am.save")}
        </Button>
        <Button size="sm" variant="quiet" onClick={onCancel} className="h-11 sm:h-8">
          {t("am.cancel")}
        </Button>
      </div>
    </form>
  );
}

function AssetPane({ slug, id, onChanged, onClose }: { slug: string; id: string; onChanged: () => Promise<void>; onClose: () => void }) {
  const t = useT();
  const [d, setD] = useState<Detail | null>(null);
  const [editing, setEditing] = useState(false);
  const [newTag, setNewTag] = useState("");
  const [notice, setNotice] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  useEffect(() => {
    let live = true;
    api<Detail>(`/api/spaces/${slug}/assets/${id}`)
      .then((out) => live && setD(out))
      .catch((e: Error) => live && setNotice({ tone: "bad", text: e.message }));
    return () => {
      live = false;
    };
  }, [slug, id]);

  async function patch(body: Record<string, unknown>) {
    setNotice(null);
    try {
      setD(await api<Detail>(`/api/spaces/${slug}/assets/${id}`, { method: "PATCH", body }));
      setNotice({ tone: "ok", text: t("am.saved") });
      await onChanged();
      return true;
    } catch (e) {
      setNotice({ tone: "bad", text: (e as Error).message });
      return false;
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
  const a = d.asset;
  const state = rightsState(a);
  const p = a.provenance;
  const NA = t("am.notRecorded");
  const prov: [string, string, boolean?][] = [];
  if (p?.flow) prov.push([t("am.p.flow"), p.flow.name]);
  if (p?.node) prov.push([t("am.p.node"), p.node.label]);
  if (p?.model) prov.push([t("am.p.model"), p.connector ? `${p.model} (${p.connector})` : p.model]);
  if (p?.prompt) prov.push([t("am.p.prompt"), p.prompt, true]);
  if (p?.source) prov.push([t("am.p.source"), `${t(`drv.src.${p.source.provider}` as MessageKey)}: ${p.source.path}`]);
  prov.push([t("am.p.by"), a.createdByName]);
  const canTag = atLeast(d.role, "member");
  const canRights = atLeast(d.role, "team_lead");

  return (
    <div className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-4">
      <div className="flex items-start gap-3">
        <span aria-hidden className="h-14 w-14 shrink-0 rounded-lg" style={{ background: tile(a.id) }} />
        <div className="min-w-0 flex-1">
          <h2 className="m-0 break-words text-[15px] font-semibold">{a.name}</h2>
          <p className="m-0 mt-0.5 text-xs text-ink-3">
            {kindOf(a)}, {t(`am.o.${a.origin}` as MessageKey)}, {day(a.createdAt)}
          </p>
        </div>
        <Button size="icon" variant="quiet" aria-label={t("am.close")} onClick={onClose} className="h-11 w-11 sm:h-9 sm:w-9">
          <span aria-hidden>×</span>
        </Button>
      </div>
      {notice && (
        <p role={notice.tone === "bad" ? "alert" : "status"} className={`m-0 text-[13px] ${notice.tone === "bad" ? "text-bad" : "text-ok"}`}>
          {notice.text}
        </p>
      )}

      <section aria-labelledby={`r-${a.id}`} className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h3 id={`r-${a.id}`} className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">
            {t("am.rights")}
          </h3>
          <Chip tone={TONE[state]} dot>
            {t(`am.r.${state}` as MessageKey)}
          </Chip>
        </div>
        {editing ? (
          <RightsForm
            initial={{ licence: a.licence ?? "", expiresAt: day(a.expiresAt), channels: a.channels, regions: a.regions }}
            onCancel={() => setEditing(false)}
            onSave={async (rights) => {
              if (await patch({ rights })) setEditing(false);
            }}
          />
        ) : (
          <>
            <dl className="m-0 grid grid-cols-[110px_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-[13px]">
              <dt className="text-ink-3">{t("am.licence")}</dt>
              <dd className="m-0">{a.licence ?? NA}</dd>
              <dt className="text-ink-3">{t("am.expiry")}</dt>
              <dd className={`m-0 ${state === "expired" ? "text-bad" : state === "soon" ? "text-warn" : ""}`}>{a.licence ? (a.expiresAt ? day(a.expiresAt) : t("am.perpetual")) : NA}</dd>
              <dt className="text-ink-3">{t("am.channels")}</dt>
              <dd className="m-0">{a.channels.length ? a.channels.map((c) => t(`am.ch.${c}` as MessageKey)).join(", ") : NA}</dd>
              <dt className="text-ink-3">{t("am.regions")}</dt>
              <dd className="m-0">{a.regions.length ? a.regions.join(", ") : NA}</dd>
            </dl>
            {state === "expired" && <p className="m-0 rounded-lg bg-bad-soft p-2.5 text-xs text-bad">{t("am.expiredNote")}</p>}
            {state === "none" && <p className="m-0 rounded-lg bg-warn-soft p-2.5 text-xs text-warn">{t("am.noneNote")}</p>}
            {a.rightsSetBy && a.rightsSetAt && <p className="m-0 text-[11px] text-ink-3">{t("am.setBy", { name: a.rightsSetBy, when: day(a.rightsSetAt) })}</p>}
            {canRights ? (
              <Button size="sm" onClick={() => setEditing(true)} className="h-11 self-start sm:h-8">
                {t("am.editRights")}
              </Button>
            ) : (
              <p className="m-0 text-[11px] text-ink-3">{t("am.leadOnly")}</p>
            )}
          </>
        )}
      </section>

      <section aria-labelledby={`p-${a.id}`} className="flex flex-col gap-2">
        <h3 id={`p-${a.id}`} className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">
          {t("am.provenance")}
        </h3>
        <dl className="m-0 flex flex-col gap-2 text-[13px]">
          {prov.map(([k, v, mono]) => (
            <div key={k} className="grid grid-cols-[110px_minmax(0,1fr)] gap-x-3">
              <dt className="text-ink-3">{k}</dt>
              <dd className={`m-0 break-words ${mono ? "font-mono text-[11.5px] text-ink-2" : ""}`}>{v}</dd>
            </div>
          ))}
          <div className="grid grid-cols-[110px_minmax(0,1fr)] gap-x-3">
            <dt className="text-ink-3">{t("am.p.approver")}</dt>
            <dd className={`m-0 ${d.approver ? "" : "text-warn"}`}>
              {d.approver ? t("am.p.approved", { name: d.approver.name, tier: t(`tier.${d.approver.tier}` as MessageKey), when: day(d.approver.at) }) : NA}
            </dd>
          </div>
        </dl>
      </section>

      <section aria-labelledby={`u-${a.id}`} className="flex flex-col gap-2">
        <h3 id={`u-${a.id}`} className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">
          {t("am.usage")}
        </h3>
        {d.usage.length === 0 ? (
          <p className="m-0 text-[13px] text-ink-3">{t("am.noUsage")}</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {d.usage.map((u) => (
              <li key={u.campaignId} className="flex items-center justify-between gap-3 text-[13px]">
                <span className="truncate">{u.title}</span>
                <span className="shrink-0 font-mono text-[11px] text-ink-2">{t("am.usageRow", { versions: u.versions, placements: u.placements })}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby={`g-${a.id}`} className="flex flex-col gap-2">
        <h3 id={`g-${a.id}`} className="m-0 text-xs font-semibold uppercase tracking-wide text-ink-3">
          {t("am.tagsOf")}
        </h3>
        <div className="flex flex-wrap gap-1.5">
          {a.tags.map((g) => (
            <span key={g} className="inline-flex h-8 items-center gap-1 rounded-full border border-line-2 pl-3 pr-1 text-xs text-ink-2">
              #{g}
              {canTag && (
                <button
                  type="button"
                  aria-label={t("am.removeTag", { tag: g })}
                  onClick={() => void patch({ tags: a.tags.filter((x) => x !== g) })}
                  className="h-7 w-7 cursor-pointer rounded-full border-0 bg-transparent text-ink-3 hover:text-bad"
                >
                  <span aria-hidden>×</span>
                </button>
              )}
            </span>
          ))}
        </div>
        {canTag && (
          <form
            className="flex gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              if (!newTag.trim()) return;
              void patch({ tags: [...a.tags, newTag] }).then((ok) => ok && setNewTag(""));
            }}
          >
            <label htmlFor={`t-${a.id}`} className="sr-only">
              {t("am.addTag")}
            </label>
            <input
              id={`t-${a.id}`}
              value={newTag}
              onChange={(e) => setNewTag(e.target.value)}
              maxLength={40}
              placeholder={t("am.addTag")}
              className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-field px-2 text-[13px] text-ink sm:h-8"
            />
            <Button size="sm" type="submit" disabled={!newTag.trim()} className="h-11 sm:h-8">
              {t("am.create")}
            </Button>
          </form>
        )}
      </section>
    </div>
  );
}
