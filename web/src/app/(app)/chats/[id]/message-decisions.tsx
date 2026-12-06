"use client";

import { DecisionCard } from "@/components/inbox/decision-view";
import type { Decision } from "@/components/inbox/queries";
import { decisionAnchor } from "@/components/runs/decision-queries";

export function MessageDecisions({ decisions, onSettled }: { decisions: Decision[]; onSettled: (decision: Decision) => void }) {
  if (decisions.length === 0) return null;
  return (
    <div className="flex min-w-0 flex-col gap-2 sm:max-w-[46rem]" data-testid="message-decisions">
      {decisions.map((decision) => (
        <div key={decision.id} id={decisionAnchor(decision.id)} tabIndex={-1} className="scroll-mt-4 rounded-md" data-testid="chat-decision" data-decision-id={decision.id} data-state={decision.state}>
          <DecisionCard decision={decision} where="run" inThread onAnswered={onSettled} onConflict={onSettled} />
        </div>
      ))}
    </div>
  );
}
