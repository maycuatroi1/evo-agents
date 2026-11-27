"use client";

import { useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { Chip, ToggleChip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { PERMISSIONS, WORKSPACE_ROLES, type WorkspaceRole } from "@/lib/access/model";
import type { UserView } from "@/lib/access/store";
import type { SyncOutcome } from "@/lib/access/run-sync";
import type { MessageKey } from "@/lib/i18n";
import type { UsersData } from "./AccessScreen";
import type { GroupsData } from "./GroupsTab";
import { Avatar, ROLE_TONE, field, label, roleKey } from "./shared";

type Filter = "all" | WorkspaceRole | "off";
const FILTERS: Filter[] = ["all", "admin", "author", "reader", "off"];
const filterKey = (f: Filter) => (f === "all" || f === "off" ? (`acc.filter.${f}` as MessageKey) : roleKey(f));
const matches = (u: UserView, f: Filter) => (f === "all" ? true : f === "off" ? u.status === "deactivated" : u.role === f && u.status !== "deactivated");

const STATUS_TONE = { active: "text-ok", invited: "text-warn", deactivated: "text-ink-3" } as const;

export function UsersTab({
  data,
  pick,
  setPick,
  reload,
  toProfiles,
  groups,
}: {
  data: UsersData;
  pick: string | null;
  setPick: (login: string) => void;
  reload: () => Promise<void>;
  toProfiles: () => void;
  groups: GroupsData | null;
}) {
  const t = useT();
  const [filter, setFilter] = useState<Filter>("all");
  const shown = data.users.filter((u) => matches(u, filter));
  const selected = data.users.find((u) => u.login === pick) ?? shown[0] ?? data.users[0];
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_400px]">
      <div className="flex min-w-0 flex-col gap-3">
        <div role="group" aria-label={t("acc.filters")} className="flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <ToggleChip key={f} pressed={filter === f} onClick={() => setFilter(f)} className="min-h-11 font-semibold">
              {t(filterKey(f))}
            </ToggleChip>
          ))}
        </div>
        <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
          <div aria-hidden className={`hidden grid-cols-[minmax(0,2fr)_90px_minmax(0,1.6fr)_minmax(0,1fr)_100px] gap-3 border-b border-line px-4 py-2.5 md:grid`}>
            {(["user", "role", "spaces", "source", "status"] as const).map((c) => (
              <span key={c} className={label}>
                {t(`acc.col.${c}` as MessageKey)}
              </span>
            ))}
          </div>
          <ul aria-label={t("acc.tab.users")} className="m-0 list-none p-0">
            {shown.map((u) => (
              <li key={u.login} className="border-b border-line last:border-b-0">
                <button
                  type="button"
                  aria-pressed={selected?.login === u.login}
                  onClick={() => setPick(u.login)}
                  className={`grid min-h-14 w-full cursor-pointer grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-3 border-0 px-4 py-2.5 text-left transition-colors duration-150 motion-reduce:transition-none md:grid-cols-[minmax(0,2fr)_90px_minmax(0,1.6fr)_minmax(0,1fr)_100px] ${
                    selected?.login === u.login ? "bg-panel-2" : "bg-transparent hover:bg-hover"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-2.5">
                    <Avatar name={u.name} />
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-semibold">{u.name}</span>
                      <span className="block truncate font-mono text-[11px] text-ink-3">{u.email ?? u.login}</span>
                    </span>
                  </span>
                  <span>
                    <Chip tone={ROLE_TONE[u.role]}>{t(roleKey(u.role))}</Chip>
                  </span>
                  <span className="hidden text-xs text-ink-2 md:block">{u.spaces.length ? u.spaces.map((s) => s.name).join(", ") : t("acc.noSpaces")}</span>
                  <span className="hidden text-xs text-ink-2 md:block">{t(`acc.source.${u.source}` as MessageKey)}</span>
                  <span className={`text-xs font-semibold ${STATUS_TONE[u.status]}`}>{t(`acc.status.${u.status}` as MessageKey)}</span>
                </button>
              </li>
            ))}
          </ul>
          {shown.length === 0 && <p className="m-0 px-4 py-3 text-sm text-ink-2">{t("acc.noUsers")}</p>}
        </div>
      </div>
      {selected && <UserPanel key={selected.login} u={selected} all={data.users} me={data.me} reload={reload} toProfiles={toProfiles} groups={groups} />}
    </div>
  );
}

function UserPanel({
  u,
  all,
  me,
  reload,
  toProfiles,
  groups,
}: {
  u: UserView;
  all: UserView[];
  me: string;
  reload: () => Promise<void>;
  toProfiles: () => void;
  groups: GroupsData | null;
}) {
  const t = useT();
  const heirs = all.filter((h) => h.login !== u.login && h.status === "active" && h.role !== "reader");
  const [heir, setHeir] = useState(heirs[0]?.login ?? "");
  const [keepName, setKeepName] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => setError(""), [u.login]);
  const self = u.login === me;
  const owned = u.owns.assets + u.owns.campaigns + u.owns.cuts;
  const mapped = groups?.mappings.find((m) => u.groups.includes(m.claim))?.claim;

  async function run(fn: () => Promise<{ sync?: SyncOutcome } & Record<string, unknown>>, done?: string) {
    setBusy(true);
    setError("");
    try {
      const out = await fn();
      const sync = out.sync;
      const synced = sync ? (sync.result === "off" ? t("acc.sync.off") : t("acc.sync.done", { target: sync.target })) : "";
      setNote([done, synced].filter(Boolean).join(" "));
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside aria-labelledby="acc-user-name" className="flex flex-col gap-4 rounded-[14px] border border-line bg-panel p-4 lg:sticky lg:top-4 lg:self-start">
      <div className="flex items-start gap-3">
        <Avatar name={u.name} size="lg" />
        <div className="min-w-0 flex-1">
          <h2 id="acc-user-name" className="m-0 truncate font-serif text-[22px] font-medium">
            {u.name}
          </h2>
          <p className="m-0 truncate font-mono text-xs text-ink-3">{u.email ?? u.login}</p>
        </div>
        <Chip tone={ROLE_TONE[u.role]}>{t(roleKey(u.role))}</Chip>
      </div>

      {u.status !== "deactivated" && (
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.roleLabel")}
          <select
            value={u.role}
            disabled={busy || self}
            onChange={(e) => void run(() => api(`/api/access/users/${encodeURIComponent(u.login)}`, { method: "PATCH", body: { role: e.target.value } }))}
            className={field}
          >
            {WORKSPACE_ROLES.map((r) => (
              <option key={r} value={r}>
                {t(roleKey(r))}
              </option>
            ))}
          </select>
        </label>
      )}

      <section aria-labelledby="acc-spaces" className="flex flex-col gap-2">
        <h3 id="acc-spaces" className={label}>
          {t("acc.spaceRoles")}
        </h3>
        {u.spaces.length === 0 && <p className="m-0 text-sm text-ink-2">{t("acc.noSpaces")}</p>}
        {u.spaces.map((s) => (
          <div key={s.slug} className="flex items-center gap-2 rounded-[10px] border border-line px-3 py-2 text-[13px]">
            <span className="min-w-0 flex-1 truncate">{s.name}</span>
            <Chip>{t(u.role === "reader" ? "acc.spaceRole.viewer" : (`acc.spaceRole.${s.role}` as MessageKey))}</Chip>
          </div>
        ))}
        <p className="m-0 text-xs leading-relaxed text-ink-3">
          {u.source === "invite" ? t("acc.sourceNote.invite") : mapped ? t("acc.sourceNote.sso", { group: mapped }) : t("acc.sourceNote.unmapped")}
        </p>
      </section>

      <section aria-labelledby="acc-can" className="flex flex-col gap-2">
        <h3 id="acc-can" className={label}>
          {t("acc.canDo")}
        </h3>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {PERMISSIONS.map((p) => {
            const r = u.can[p];
            return (
              <li key={p} className="flex items-center gap-2 text-[13px]">
                <span aria-hidden className={`h-2 w-2 shrink-0 rounded-full ${r.allowed ? "bg-ok" : "bg-ink-3"}`} />
                <span className="min-w-0 flex-1">{t(`acc.perm.${p}` as MessageKey)}</span>
                <span className="text-xs text-ink-3">{t(u.status === "deactivated" ? "acc.from.deactivated" : (`acc.from.${r.source}` as MessageKey))}</span>
                <span className={`w-9 text-right font-semibold ${r.allowed ? "text-ok" : "text-ink-3"}`}>{t(r.allowed ? "acc.on" : "acc.off")}</span>
              </li>
            );
          })}
        </ul>
        <Button className="min-h-11 self-start" onClick={toProfiles}>
          {t("acc.openProfiles")}
        </Button>
      </section>

      {note && (
        <p role="status" className="m-0 text-sm text-ink-2">
          {note}
        </p>
      )}
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}

      {u.status === "deactivated" ? (
        u.deactivation && (
          <section className="flex flex-col gap-2 rounded-[12px] border border-line-2 p-3.5 text-[13px] text-ink-2">
            <p className="m-0">{t("acc.deact.was", { date: u.deactivation.at.slice(0, 10), n: u.deactivation.moved, heir: u.deactivation.heir })}</p>
            {u.deactivation.undoUntil && (
              <>
                <p className="m-0 text-xs text-ink-3">{t("acc.deact.undoUntil", { date: u.deactivation.undoUntil.slice(0, 10) })}</p>
                <Button
                  className="min-h-11 self-start"
                  disabled={busy}
                  onClick={() => void run(() => api(`/api/access/users/${encodeURIComponent(u.login)}/reactivate`, { method: "POST", body: {} }))}
                >
                  {t("acc.deact.undo")}
                </Button>
              </>
            )}
          </section>
        )
      ) : self ? (
        <p className="m-0 text-xs text-ink-3">{t("acc.deact.self")}</p>
      ) : (
        <section aria-labelledby="acc-deact" className="flex flex-col gap-2.5 rounded-[12px] border border-line-2 p-3.5">
          <h3 id="acc-deact" className="m-0 text-[13px] font-semibold">
            {t("acc.deact.title")}
          </h3>
          <p className="m-0 text-[13px] leading-normal text-ink-2">
            {t("acc.deact.body", { name: u.name, assets: u.owns.assets, campaigns: u.owns.campaigns, cuts: u.owns.cuts })}
          </p>
          {heirs.length === 0 ? (
            <p className="m-0 text-xs text-ink-3">{t("acc.deact.noHeir")}</p>
          ) : (
            <>
              <div role="group" aria-labelledby="acc-heir" className="flex flex-wrap items-center gap-1.5">
                <span id="acc-heir" className="text-xs text-ink-3">
                  {t("acc.deact.moveTo")}
                </span>
                {heirs.map((h) => (
                  <ToggleChip key={h.login} pressed={heir === h.login} onClick={() => setHeir(h.login)} className="min-h-11 font-semibold">
                    {h.name}
                  </ToggleChip>
                ))}
              </div>
              <label className="flex min-h-11 cursor-pointer items-center gap-2 text-[13px] text-ink-2">
                <input type="checkbox" checked={keepName} onChange={(e) => setKeepName(e.target.checked)} className="h-4 w-4 accent-[var(--signal)]" />
                {t("acc.deact.keepName")}
              </label>
              <p className="m-0 text-xs text-ink-3">{t("acc.deact.foot")}</p>
              <Button
                variant="danger"
                className="min-h-11 self-start"
                disabled={busy || !heir}
                onClick={() =>
                  void run(
                    () => api(`/api/access/users/${encodeURIComponent(u.login)}/deactivate`, { method: "POST", body: { heir, keepName } }),
                    t("acc.deact.done", { name: u.name, n: owned, heir: heirs.find((h) => h.login === heir)?.name ?? heir }),
                  )
                }
              >
                {t("acc.deact.button", { n: u.owns.assets })}
              </Button>
            </>
          )}
        </section>
      )}
    </aside>
  );
}
