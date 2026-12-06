"use client";

import {
  ArrowUpCircle,
  Ban,
  Box,
  CircleCheck,
  CircleDashed,
  Cpu,
  KeyRound,
  PackageCheck,
  Plug,
  ShieldCheck,
} from "lucide-react";
import { useTranslations } from "next-intl";

import { Tag } from "@/components/data/identifier";
import { type StatusLook, StatusPill, type StatusPillProps } from "@/components/status/status-badge";
import type { Plugin, PluginPermission, ProjectPlugin } from "@/lib/plugin-queries";
import { cn } from "@/lib/utils";

type StoreState = Plugin["state"];
type ProjectState = "enabled" | "notEnabled" | "disabled";

export const STORE_LOOKS = {
  available: { tone: "neutral", icon: CircleDashed },
  installed: { tone: "success", icon: CircleCheck },
  disabled: { tone: "danger", icon: Ban },
} as const satisfies Record<StoreState, StatusLook>;

export const PROJECT_LOOKS = {
  enabled: { tone: "success", icon: Plug },
  notEnabled: { tone: "neutral", icon: CircleDashed },
  disabled: { tone: "danger", icon: Ban },
} as const satisfies Record<ProjectState, StatusLook>;

export function StoreStateBadge({ state, ...props }: StatusPillProps & { state: StoreState }) {
  const t = useTranslations("plugins.state");
  return (
    <StatusPill look={STORE_LOOKS[state]} label={t(state)} data-status={state} data-testid="plugin-state" {...props} />
  );
}

export function projectState(plugin: ProjectPlugin): ProjectState {
  if (plugin.state === "disabled") return "disabled";
  return plugin.enabled ? "enabled" : "notEnabled";
}

export function ProjectStateBadge({ plugin, ...props }: StatusPillProps & { plugin: ProjectPlugin }) {
  const t = useTranslations("plugins.state");
  const state = projectState(plugin);
  return (
    <StatusPill
      look={PROJECT_LOOKS[state]}
      label={t(state)}
      data-status={state}
      data-testid="plugin-project-state"
      {...props}
    />
  );
}

export function TierTag({ tier }: { tier: Plugin["tier"] }) {
  const t = useTranslations("plugins.tier");
  const Icon = tier === "core" ? Cpu : Box;
  const hint = t(tier === "core" ? "coreHint" : "isolatedHint");
  return (
    <Tag title={hint} data-tier={tier} data-testid="plugin-tier">
      <Icon aria-hidden="true" />
      {t(tier)}
      <span className="sr-only">: {hint}</span>
    </Tag>
  );
}

export function UpgradeTag({ version }: { version: string }) {
  const t = useTranslations("plugins");
  return (
    <Tag className="bg-attention-soft text-attention" data-testid="plugin-upgrade">
      <ArrowUpCircle aria-hidden="true" />
      {t("upgrade", { version })}
    </Tag>
  );
}

export function ImageTag() {
  const t = useTranslations("plugins");
  return (
    <Tag data-testid="plugin-from-image">
      <PackageCheck aria-hidden="true" />
      {t("fromImage")}
    </Tag>
  );
}

export function SandboxTag() {
  const t = useTranslations("plugins.page");
  return (
    <Tag title={t("sandboxedHint")} data-testid="plugin-sandboxed">
      <ShieldCheck aria-hidden="true" />
      {t("sandboxed")}
      <span className="sr-only">: {t("sandboxedHint")}</span>
    </Tag>
  );
}

export const PERMISSION_CODES = [
  "runs:read",
  "runs:dispatch",
  "chats:read",
  "chats:write",
  "plans:read",
  "memories:read",
  "notifications:send",
] as const;
type PermissionCode = (typeof PERMISSION_CODES)[number];

function isPermissionCode(name: string): name is PermissionCode {
  return (PERMISSION_CODES as readonly string[]).includes(name);
}

export function PermissionList({
  permissions,
  pending = [],
  className,
  testId,
}: {
  permissions: readonly (string | PluginPermission)[];
  pending?: readonly string[];
  className?: string;
  testId?: string;
}) {
  const t = useTranslations("plugins.permissions");
  if (permissions.length === 0) {
    return (
      <p className={cn("text-sm text-muted-foreground", className)} data-testid={testId}>
        {t("none")}
      </p>
    );
  }
  return (
    <ul className={cn("flex flex-col gap-2.5", className)} data-testid={testId}>
      {permissions.map((item) => {
        const name = typeof item === "string" ? item : item.name;
        const text = isPermissionCode(name) ? t(`text.${name}`) : typeof item === "string" ? name : item.text;
        return (
          <li key={name} className="flex items-start gap-2.5" data-permission={name}>
            <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div className="flex min-w-0 flex-col gap-0.5">
              <span className="flex flex-wrap items-center gap-2">
                <span className="text-sm text-foreground">{text}</span>
                {pending.includes(name) ? <Tag className="bg-attention-soft text-attention">{t("new")}</Tag> : null}
              </span>
              <code className="font-mono text-xs text-fg-subtle">{name}</code>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
