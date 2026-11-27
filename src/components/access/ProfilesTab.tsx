"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { useT } from "@/components/ui/PrefsProvider";
import { inherited, PERMISSIONS, WORKSPACE_ROLES, type Level, type Permission, type Setting, type WorkspaceRole } from "@/lib/access/model";
import type { UserView } from "@/lib/access/store";
import type { MessageKey } from "@/lib/i18n";
import { field, label, roleKey } from "./shared";

// The matrix of the five permissions over the three levels: the account default, each role, and one person picked
// for an override. A dashed switch inherits from the level to its left; setting it back to that value clears it.

interface Column {
  level: Level;
  subject: string;
  role: WorkspaceRole;
  title: string;
  sub: string;
}

export function ProfilesTab({ users }: { users: UserView[] }) {
  const t = useT();
  const [settings, setSettings] = useState<Setting[] | null>(null);
  const [error, setError] = useState("");
  const people = users.filter((u) => u.status !== "deactivated");
  const [who, setWho] = useState(people[0]?.id ?? "");
  const person = people.find((u) => u.id === who) ?? people[0];

  const load = useCallback(async () => {
    try {
      setSettings((await api<{ settings: Setting[] }>("/api/access/profiles")).settings);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const cols: Column[] = [
    { level: "account", subject: "", role: "author", title: t("acc.col.account"), sub: t("acc.level.account") },
    ...WORKSPACE_ROLES.map((r) => ({ level: "role" as const, subject: r, role: r, title: t(roleKey(r)), sub: t("acc.level.role") })),
    ...(person ? [{ level: "user" as const, subject: person.id, role: person.role, title: t("acc.col.override"), sub: person.name }] : []),
  ];

  async function flip(c: Column, p: Permission, next: boolean, inherit: boolean) {
    setError("");
    try {
      const out = await api<{ settings: Setting[] }>("/api/access/profiles", {
        method: "PUT",
        body: { level: c.level, subject: c.subject, permission: p, allowed: next === inherit ? null : next },
      });
      setSettings(out.settings);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <p className="m-0 max-w-[760px] text-[13px] leading-normal text-ink-2">{t("acc.profiles.note")}</p>
      {people.length > 0 && (
        <label className="flex flex-wrap items-center gap-2 text-sm text-ink-2">
          {t("acc.profiles.for")}
          <select value={person?.id ?? ""} onChange={(e) => setWho(e.target.value)} className={field}>
            {people.map((u) => (
              <option key={u.id} value={u.id}>
                {u.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      {!settings ? (
        !error && <p className="m-0 text-ink-2">{t("acc.loading")}</p>
      ) : (
        <div className="overflow-x-auto rounded-[14px] border border-line bg-panel">
          <table className="w-full min-w-[640px] border-collapse">
            <thead>
              <tr className="border-b border-line">
                <th scope="col" className={`${label} px-4 py-2.5 text-left`}>
                  {t("acc.col.perm")}
                </th>
                {cols.map((c) => (
                  <th key={`${c.level}:${c.subject}`} scope="col" className={`${label} px-2 py-2.5 text-center`}>
                    {c.title}
                    <span className="block font-normal normal-case tracking-normal">{c.sub}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {PERMISSIONS.map((p) => (
                <tr key={p} className="border-b border-line last:border-b-0">
                  <th scope="row" className="px-4 py-3 text-left">
                    <span className="block text-[13px] font-semibold">{t(`acc.perm.${p}` as MessageKey)}</span>
                    <span className="block text-xs font-normal text-ink-3">{t(`acc.permNote.${p}` as MessageKey)}</span>
                  </th>
                  {cols.map((c) => {
                    const own = settings.find((s) => s.level === c.level && s.subject === c.subject && s.permission === p);
                    const inherit = inherited(settings, c.level, c.subject, c.role, p);
                    const on = own ? own.allowed : inherit;
                    return (
                      <td key={`${c.level}:${c.subject}`} className="px-2 py-3 text-center">
                        <span className="inline-flex flex-col items-center gap-1">
                          <button
                            type="button"
                            role="switch"
                            aria-checked={on}
                            aria-label={t("acc.cell.aria", { perm: t(`acc.perm.${p}` as MessageKey), col: `${c.title} ${c.sub}` })}
                            onClick={() => void flip(c, p, !on, inherit)}
                            className={`relative flex h-11 w-11 cursor-pointer items-center justify-center border-0 bg-transparent p-0`}
                          >
                            <span
                              aria-hidden
                              className={`relative h-5 w-[34px] rounded-full border transition-colors duration-150 motion-reduce:transition-none ${
                                on ? "border-signal bg-signal" : "border-line-2 bg-panel-2"
                              } ${own ? "" : "border-dashed"}`}
                            >
                              <span
                                className={`absolute top-[2px] h-3.5 w-3.5 rounded-full transition-[left] duration-150 motion-reduce:transition-none ${
                                  on ? "left-[16px] bg-on-signal" : "left-[2px] bg-ink-3"
                                }`}
                              />
                            </span>
                          </button>
                          <span className={`text-[10.5px] ${own ? "text-signal-ink" : "text-ink-3"}`}>{t(own ? "acc.cell.set" : "acc.cell.inherit")}</span>
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="m-0 flex items-center gap-2 text-xs text-ink-3">
        <span aria-hidden className="inline-block h-3 w-6 rounded-full border border-dashed border-line-2" />
        {t("acc.profiles.legend")}
      </p>
    </div>
  );
}
