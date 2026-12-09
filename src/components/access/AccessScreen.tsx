"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api } from "@/components/create/api";
import { MfaPolicySwitch } from "@/components/auth/AuthForms";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { SPACE_ROLES, WORKSPACE_ROLES, type WorkspaceRole } from "@/lib/access/model";
import type { UserView } from "@/lib/access/store";
import type { MessageKey } from "@/lib/i18n";
import { AuditTab } from "./AuditTab";
import { GroupsTab, type GroupsData } from "./GroupsTab";
import { InvitesList } from "./InvitesList";
import { McpTab } from "./McpTab";
import { ProfilesTab } from "./ProfilesTab";
import { SpacesTab } from "./SpacesTab";
import { SsoPanel } from "./SsoPanel";
import { UsersTab } from "./UsersTab";
import { field, roleKey } from "./shared";

// The Access screen: four tabs over the access routes (/api/access/...). Users lists the members with their roles,
// spaces and what their profile lets them do, and deactivates a person with the move of their work; Groups and SSO
// maps IdP groups to roles; Permission profiles sets the switches at three levels; Audit log shows every change.

export type Tab = "users" | "groups" | "profiles" | "spaces" | "mcp" | "audit";
const TABS: { id: Tab; key: MessageKey }[] = [
  { id: "users", key: "acc.tab.users" },
  { id: "groups", key: "acc.tab.groups" },
  { id: "profiles", key: "acc.tab.profiles" },
  { id: "spaces", key: "acc.tab.spaces" },
  { id: "mcp", key: "acc.tab.mcp" },
  { id: "audit", key: "acc.tab.audit" },
];

export interface UsersData {
  users: UserView[];
  me: string;
}

export function AccessScreen() {
  const t = useT();
  const [tab, setTab] = useState<Tab>("users");
  const [users, setUsers] = useState<UsersData | null>(null);
  const [groups, setGroups] = useState<GroupsData | null>(null);
  const [error, setError] = useState("");
  const [inviting, setInviting] = useState(false);
  const [pick, setPick] = useState<string | null>(null);
  const [invitesSeen, setInvitesSeen] = useState(0);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const loadUsers = useCallback(async () => {
    try {
      setUsers(await api<UsersData>("/api/access/users"));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  const loadGroups = useCallback(async () => {
    try {
      setGroups(await api<GroupsData>("/api/access/groups"));
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void loadUsers();
    void loadGroups();
  }, [loadUsers, loadGroups]);

  function onTabKey(e: KeyboardEvent<HTMLDivElement>) {
    const at = TABS.findIndex((x) => x.id === tab);
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    const jump = e.key === "Home" ? 0 : e.key === "End" ? TABS.length - 1 : null;
    if (step === undefined && jump === null) return;
    e.preventDefault();
    const next = jump ?? (at + step! + TABS.length) % TABS.length;
    setTab(TABS[next]!.id);
    tabRefs.current[next]?.focus();
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-[1_1_320px]">
          <h1 className="m-0 text-2xl font-semibold">{t("page.access")}</h1>
          <p className="mt-1 mb-0 max-w-prose text-ink-2">{t("acc.lead")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <MfaPolicySwitch />
          {users && groups && (
            <Chip mono>{t("acc.counts", { users: users.users.filter((u) => u.status !== "deactivated").length, groups: groups.mappings.length })}</Chip>
          )}
          <Button variant="primary" className="min-h-11" aria-expanded={inviting} onClick={() => setInviting((v) => !v)}>
            {t("acc.invite")}
          </Button>
        </div>
      </div>
      {inviting && (
        <InviteForm
          spaces={groups?.spaces ?? []}
          close={() => setInviting(false)}
          done={async () => {
            await loadUsers();
            setInvitesSeen((n) => n + 1);
            setTab("users");
          }}
        />
      )}
      <div role="tablist" aria-label={t("acc.views")} onKeyDown={onTabKey} className="flex overflow-x-auto border-b border-line">
        {TABS.map((x, i) => (
          <button
            key={x.id}
            ref={(el) => {
              tabRefs.current[i] = el;
            }}
            type="button"
            role="tab"
            id={`acc-tab-${x.id}`}
            aria-selected={tab === x.id}
            aria-controls={`acc-panel-${x.id}`}
            tabIndex={tab === x.id ? 0 : -1}
            onClick={() => setTab(x.id)}
            className={`-mb-px min-h-11 shrink-0 cursor-pointer border-0 border-b-2 bg-transparent px-3.5 text-sm font-semibold transition-colors duration-150 motion-reduce:transition-none ${
              tab === x.id ? "border-signal text-ink" : "border-transparent text-ink-2 hover:text-ink"
            }`}
          >
            {t(x.key)}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <div role="tabpanel" id={`acc-panel-${tab}`} aria-labelledby={`acc-tab-${tab}`}>
        {tab === "users" && (
          <div className="flex flex-col gap-6">
            {users ? (
              <UsersTab data={users} pick={pick} setPick={setPick} reload={loadUsers} toProfiles={() => setTab("profiles")} groups={groups} />
            ) : (
              !error && <p className="m-0 text-ink-2">{t("acc.loading")}</p>
            )}
            <InvitesList key={invitesSeen} changed={loadUsers} />
          </div>
        )}
        {tab === "groups" && (
          <div className="flex flex-col gap-6">
            {groups ? <GroupsTab data={groups} reload={loadGroups} /> : <p className="m-0 text-ink-2">{t("acc.loading")}</p>}
            <SsoPanel changed={loadGroups} />
          </div>
        )}
        {tab === "profiles" && <ProfilesTab users={users?.users ?? []} />}
        {tab === "spaces" && <SpacesTab />}
        {tab === "mcp" && <McpTab />}
        {tab === "audit" && <AuditTab />}
      </div>
    </div>
  );
}

function InviteForm({ spaces, close, done }: { spaces: GroupsData["spaces"]; close: () => void; done: () => Promise<void> }) {
  const t = useT();
  const [role, setRole] = useState<WorkspaceRole>("author");
  const [space, setSpace] = useState("");
  const [spaceRole, setSpaceRole] = useState<string>("member");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setBusy(true);
    try {
      await api("/api/access/users", {
        method: "POST",
        body: { email: form.get("email"), name: form.get("name"), role, space: space || null, spaceRole: space ? spaceRole : null },
      });
      close();
      await done();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit} aria-labelledby="acc-invite" className="flex flex-col gap-3 rounded-[14px] border border-line bg-panel p-4">
      <h2 id="acc-invite" className="m-0 text-base font-semibold">
        {t("acc.inviteForm.title")}
      </h2>
      <p className="m-0 text-[13px] text-ink-2">{t("acc.inviteForm.note")}</p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.inviteForm.email")}
          <input name="email" type="email" required maxLength={254} autoComplete="off" className={field} />
        </label>
        <label className="flex flex-col gap-1 text-sm text-ink-2">
          {t("acc.inviteForm.name")}
          <input name="name" maxLength={80} autoComplete="off" className={field} />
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
          {t("acc.inviteForm.space")}
          <select value={space} onChange={(e) => setSpace(e.target.value)} className={field}>
            <option value="">{t("acc.inviteForm.noSpace")}</option>
            {spaces.map((s) => (
              <option key={s.slug} value={s.slug}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        {space && (
          <label className="flex flex-col gap-1 text-sm text-ink-2">
            {t("acc.inviteForm.spaceRole")}
            <select value={spaceRole} onChange={(e) => setSpaceRole(e.target.value)} className={field}>
              {SPACE_ROLES.map((r) => (
                <option key={r} value={r}>
                  {t(`acc.spaceRole.${r}` as MessageKey)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" className="min-h-11" disabled={busy}>
          {t("acc.inviteForm.send")}
        </Button>
        <Button className="min-h-11" onClick={close}>
          {t("acc.inviteForm.cancel")}
        </Button>
      </div>
    </form>
  );
}
