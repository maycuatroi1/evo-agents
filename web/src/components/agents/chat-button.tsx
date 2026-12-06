"use client";

import { MessagesSquare } from "lucide-react";
import { useTranslations } from "next-intl";

import { notifyFailure } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { useCanChat, useDirectChat } from "@/hooks/use-direct-chat";
import type { Agent } from "@/lib/agents";

import { useAgentFailure } from "./hooks";

export function ChatWithAgent({ agent, compact = false }: { agent: Pick<Agent, "handle" | "name" | "project" | "deleted_at">; compact?: boolean }) {
  const t = useTranslations("agents.chat");
  const failure = useAgentFailure();
  const allowed = useCanChat(agent.project);
  const direct = useDirectChat({ onError: (error, handle) => notifyFailure(t("failed", { handle }), failure(error)) });
  if (!allowed || agent.deleted_at !== null) return null;
  const busy = direct.opening === agent.handle;
  return (
    <Button
      type="button"
      variant="outline"
      size={compact ? "icon-sm" : "default"}
      busy={busy}
      onClick={() => direct.open(agent.handle)}
      aria-label={compact ? t("label", { name: agent.name }) : undefined}
      title={compact ? t("label", { name: agent.name }) : undefined}
      data-testid="agent-chat"
      data-handle={agent.handle}
    >
      <MessagesSquare aria-hidden="true" />
      {compact ? null : t("button")}
    </Button>
  );
}
