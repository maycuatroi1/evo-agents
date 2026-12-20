"use client";

import { CalendarClock, ServerOff } from "lucide-react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";

import { Day } from "./account-cells";
import { preloadLogin } from "./login-lazy";
import { isClaudeAccount, renewalDue } from "./model";
import type { Account } from "./queries";

export function RenewNotice({ accounts, now, onRenew }: { accounts: Account[]; now: number; onRenew: (account: Account) => void }) {
  const t = useTranslations("accounts.renewNotice");
  const due = accounts
    .flatMap((account) => {
      const when = isClaudeAccount(account) && account.state !== "expired" ? renewalDue(account, now) : null;
      return when ? [{ account, when }] : [];
    })
    .sort((a, b) => a.when.at.localeCompare(b.when.at));
  if (due.length === 0) return null;
  return (
    <section
      aria-labelledby="accounts-renew-title"
      className="flex items-start gap-2.5 rounded-md border border-attention/20 bg-attention-soft px-3 py-2.5 text-sm text-attention"
      data-testid="accounts-renew-notice"
    >
      <CalendarClock className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="flex min-w-0 flex-col gap-1.5">
        <h2 id="accounts-renew-title" className="font-medium">
          {t("title", { count: due.length })}
        </h2>
        <ul className="flex flex-col gap-1">
          {due.map(({ account, when }) => (
            <li key={account.name} className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="font-mono text-[13px] [overflow-wrap:anywhere]">{account.name}</span>
              <span>{t.rich("ends", { day: () => <Day value={when.at} /> })}</span>
              <Button
                type="button"
                variant="link"
                size="sm"
                className="h-auto px-0 text-attention underline underline-offset-4"
                onClick={() => onRenew(account)}
                onPointerEnter={preloadLogin}
                onFocus={preloadLogin}
                aria-label={t("renewLabel", { name: account.name })}
                data-testid="accounts-renew-notice-renew"
              >
                {t("renew")}
              </Button>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function GatewayNotice({ state }: { state: "off" | "error" }) {
  const t = useTranslations("accounts.provider.gateway");
  return (
    <section
      role="status"
      className="flex items-start gap-2.5 rounded-md border border-attention/20 bg-attention-soft px-3 py-2.5 text-sm text-attention"
      data-testid="accounts-gateway-notice"
      data-state={state}
    >
      <ServerOff className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="flex min-w-0 flex-col gap-0.5">
        <h2 className="font-medium">{t(`${state}Title`)}</h2>
        <p className="text-pretty">{t(`${state}Text`)}</p>
      </div>
    </section>
  );
}
