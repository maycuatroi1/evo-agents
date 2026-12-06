"use client";

import { Bot, FolderKanban, Server, UserRoundCog } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { createContext, type ReactNode, useContext } from "react";

import { AgentAvatar } from "@/components/data/agent-avatar";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { agentHref } from "@/lib/agent-queries";
import type { ChatAgent } from "@/lib/chats";
import { cn } from "@/lib/utils";

export type AgentTab = "workers" | "accounts";
export const AGENT_TABS: readonly AgentTab[] = ["workers", "accounts"];

export type AgentTarget = Pick<ChatAgent, "project" | "handle" | "name" | "color" | "icon_url" | "deleted"> & { is_default?: boolean };

export const AgentActionsContext = createContext<((agent: AgentTarget, tab: AgentTab) => void) | null>(null);

const TRIGGER = "cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card";

export function AgentMenu({
  agent,
  children,
  shape = "round",
  align = "start",
  className,
  testId = "agent-menu-open",
}: {
  agent: AgentTarget;
  children: ReactNode;
  shape?: "round" | "text";
  align?: "start" | "end";
  className?: string;
  testId?: string;
}) {
  const t = useTranslations("chats.agentMenu");
  const open = useContext(AgentActionsContext);
  if (!open) return <>{children}</>;
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={shape === "round" ? t("open", { name: agent.name }) : undefined}
          className={cn(TRIGGER, shape === "round" ? "shrink-0 rounded-full" : "max-w-full min-w-0 rounded-xs text-left hover:underline", className)}
          data-testid={testId}
          data-handle={agent.handle}
        >
          {children}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align={align} className="w-72" data-testid="agent-menu" data-handle={agent.handle}>
        <DropdownMenuLabel className="flex min-w-0 items-center gap-2.5 py-2 font-normal">
          <AgentAvatar agent={agent} />
          <span className="flex min-w-0 flex-col">
            <span className="truncate text-sm font-medium text-foreground">{agent.name}</span>
            <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
              <span className="truncate font-mono">@{agent.handle}</span>
              <FolderKanban className="size-3 shrink-0" aria-hidden="true" />
              <span className="sr-only">{t("project")}</span>
              <span className="truncate">{agent.project}</span>
            </span>
          </span>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild data-testid="agent-menu-page">
          <Link href={agentHref(agent.project, agent.handle)}>
            <Bot aria-hidden="true" />
            {t("page")}
          </Link>
        </DropdownMenuItem>
        {agent.deleted ? null : (
          <>
            <DropdownMenuItem onSelect={() => open(agent, "workers")} data-testid="agent-menu-workers">
              <Server aria-hidden="true" />
              {t("workers")}
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => open(agent, "accounts")} data-testid="agent-menu-accounts">
              <UserRoundCog aria-hidden="true" />
              {t("accounts")}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
