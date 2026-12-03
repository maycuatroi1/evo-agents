"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { InviteView } from "@/lib/auth/invites";
import type { MessageKey } from "@/lib/i18n";
import { ROLE_TONE, label, roleKey, when } from "./shared";

// The invitations of the last 90 days under the Users tab: who, which role, what became of the link, and Revoke for
// one still open.

const STATUS_TONE = { open: "text-warn", accepted: "text-ok", revoked: "text-ink-3", expired: "text-ink-3" } as const;

export function InvitesList({ changed }: { changed: () => Promise<void> }) {
  const t = useT();
  const [invites, setInvites] = useState<InviteView[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setInvites((await api<{ invites: InviteView[] }>("/api/access/invites")).invites);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  async function revoke(i: InviteView) {
    setError("");
    try {
      await api(`/api/access/invites/${i.id}`, { method: "DELETE" });
      await Promise.all([load(), changed()]);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <section aria-labelledby="acc-invites" className="flex flex-col gap-2">
      <h2 id="acc-invites" className={label}>
        {t("acc.invites.title")}
      </h2>
      <ul className="m-0 list-none overflow-hidden rounded-[14px] border border-line bg-panel p-0">
        {(invites ?? []).map((i) => (
          <li key={i.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2.5 last:border-b-0">
            <span className="min-w-0 flex-[1_1_220px] text-sm [overflow-wrap:anywhere]">
              {i.name && i.name !== i.email ? `${i.name}, ` : ""}
              {i.email}
            </span>
            <Chip tone={ROLE_TONE[i.role]}>{t(roleKey(i.role))}</Chip>
            {i.space && i.spaceRole && (
              <span className="text-xs text-ink-2">
                {i.space}: {t(`acc.spaceRole.${i.spaceRole}` as MessageKey)}
              </span>
            )}
            <span className={`text-xs ${STATUS_TONE[i.status]}`}>{t(`acc.invites.status.${i.status}` as MessageKey, { at: when(i.expiresAt) })}</span>
            {i.status === "open" && (
              <Button className="min-h-11" variant="quiet" aria-label={t("acc.invites.revoke", { email: i.email })} onClick={() => void revoke(i)}>
                {t("acc.invites.revokeShort")}
              </Button>
            )}
          </li>
        ))}
        {invites?.length === 0 && <li className="px-4 py-3 text-sm text-ink-2">{t("acc.invites.none")}</li>}
      </ul>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
    </section>
  );
}
