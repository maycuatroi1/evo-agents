"use client";

import { useState, type FormEvent } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { SPACE_ROLES, WORKSPACE_ROLES, type WorkspaceRole } from "@/lib/access/model";
import type { MappingView } from "@/lib/access/store";
import type { MessageKey } from "@/lib/i18n";
import { ROLE_TONE, field, label, roleKey } from "./shared";

export interface GroupsData {
  mappings: MappingView[];
  spaces: { slug: string; name: string }[];
  issuer: string | null;
  dev?: boolean;
}

const GRID = "md:grid-cols-[minmax(0,1.6fr)_90px_minmax(0,1.6fr)_80px_48px]";

export function GroupsTab({ data, reload }: { data: GroupsData; reload: () => Promise<void> }) {
  const t = useT();
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  async function remove(m: MappingView) {
    setError("");
    try {
      await api(`/api/access/groups/${m.id}`, { method: "DELETE" });
      await reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <div className="flex flex-col gap-3">
      <p className="m-0 max-w-[760px] text-[13px] leading-normal text-ink-2">{t("acc.groups.note")}</p>
      <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
        <div aria-hidden className={`hidden gap-3 border-b border-line px-4 py-2.5 md:grid ${GRID}`}>
          {(["claim", "role", "spaceRole", "members"] as const).map((c) => (
            <span key={c} className={label}>
              {t(`acc.col.${c}` as MessageKey)}
            </span>
          ))}
        </div>
        <ul aria-label={t("acc.tab.groups")} className="m-0 list-none p-0">
          {data.mappings.map((m) => (
            <li key={m.id} className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 border-b border-line px-4 py-2.5 last:border-b-0 ${GRID}`}>
              <span className="min-w-0 font-mono text-xs [overflow-wrap:anywhere]">groups={m.claim}</span>
              <span>
                <Chip tone={ROLE_TONE[m.workspaceRole]}>{t(roleKey(m.workspaceRole))}</Chip>
              </span>
              <span className="text-xs text-ink-2">
                {m.spaceName && m.spaceRole ? `${m.spaceName}: ${t(`acc.spaceRole.${m.spaceRole}` as MessageKey)}` : t("acc.groups.noSpaceRole")}
              </span>
              <span className="font-mono text-xs text-ink-2">{m.members}</span>
              <Button size="icon" variant="quiet" className="min-h-11 min-w-11" aria-label={t("acc.groups.remove", { claim: m.claim })} onClick={() => void remove(m)}>
                <svg aria-hidden width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                  <path d="M18 6 6 18M6 6l12 12" />
                </svg>
              </Button>
            </li>
          ))}
        </ul>
        {data.mappings.length === 0 && <p className="m-0 px-4 py-3 text-sm text-ink-2">{t("acc.groups.none")}</p>}
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      {adding ? (
        <MappingForm spaces={data.spaces} close={() => setAdding(false)} reload={reload} />
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <Button className="min-h-11" onClick={() => setAdding(true)}>
            {t("acc.groups.add")}
          </Button>
          <span className="text-xs text-ink-3">{data.issuer ? t("acc.groups.issuer", { issuer: data.issuer }) : t(data.dev ? "acc.groups.dev" : "acc.groups.noConnection")}</span>
        </div>
      )}
    </div>
  );
}

function MappingForm({ spaces, close, reload }: { spaces: GroupsData["spaces"]; close: () => void; reload: () => Promise<void> }) {
  const t = useT();
  const [role, setRole] = useState<WorkspaceRole>("author");
  const [space, setSpace] = useState("");
  const [spaceRole, setSpaceRole] = useState<string>("member");
  const [error, setError] = useState("");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const claim = String(new FormData(e.currentTarget).get("claim") ?? "").trim();
    try {
      await api("/api/access/groups", { method: "POST", body: { claim, workspaceRole: role, space: space || null, spaceRole: space ? spaceRole : null } });
      close();
      await reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-3 rounded-[14px] border border-line bg-panel p-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.groups.claim")}
          <input name="claim" required maxLength={200} autoComplete="off" className={`${field} font-mono`} />
        </label>
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.roleLabel")}
          <select value={role} onChange={(e) => setRole(e.target.value as WorkspaceRole)} className={field}>
            {WORKSPACE_ROLES.map((r) => (
              <option key={r} value={r}>
                {t(roleKey(r))}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.groups.space")}
          <select value={space} onChange={(e) => setSpace(e.target.value)} className={field}>
            <option value="">{t("acc.groups.anySpace")}</option>
            {spaces.map((s) => (
              <option key={s.slug} value={s.slug}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.col.spaceRole")}
          <select value={spaceRole} disabled={!space} onChange={(e) => setSpaceRole(e.target.value)} className={field}>
            {SPACE_ROLES.map((r) => (
              <option key={r} value={r}>
                {t(`acc.spaceRole.${r}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" className="min-h-11">
          {t("acc.groups.add")}
        </Button>
        <Button className="min-h-11" onClick={close}>
          {t("acc.inviteForm.cancel")}
        </Button>
      </div>
    </form>
  );
}
