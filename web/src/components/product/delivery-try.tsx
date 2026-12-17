"use client";

import { Ban, CircleCheck, CircleDashed, CircleMinus, CircleX, RotateCcw } from "lucide-react";
import { useTranslations } from "next-intl";
import { useReducer } from "react";

import { Button } from "@/components/ui/button";

import {
  blockers,
  criteriaOf,
  decisionOf,
  INITIAL_STATE,
  NEW_THRESHOLD,
  reduce,
  type Status,
} from "./delivery-model";

const STATUS_STYLE: Record<Status, { icon: typeof CircleCheck; className: string }> = {
  passed: { icon: CircleCheck, className: "bg-success-soft text-success" },
  unchecked: { icon: CircleDashed, className: "bg-attention-soft text-attention" },
  failed: { icon: CircleX, className: "bg-danger-soft text-danger" },
  waived: { icon: CircleMinus, className: "bg-muted text-muted-foreground" },
};

export function DeliveryTry() {
  const t = useTranslations("product.try");
  const [state, dispatch] = useReducer(reduce, INITIAL_STATE);
  const changed = state.threshold === NEW_THRESHOLD;
  const blocking = blockers(state);
  const decision = decisionOf(state);

  return (
    <div className="flex flex-col gap-6" data-testid="delivery-try">
      <p className="max-w-prose text-sm leading-6 text-muted-foreground" data-testid="delivery-try-simulation">{t("fiction")}</p>
      <div className="grid gap-8 lg:grid-cols-2 lg:gap-12">
        <div className="flex min-w-0 flex-col gap-6">
          <section aria-labelledby="try-chain" className="flex flex-col gap-3">
            <h3 id="try-chain" className="text-lg font-semibold">{t("chainLabel")}</h3>
            <dl className="grid grid-cols-[minmax(0,7rem)_minmax(0,1fr)] gap-x-4 gap-y-2 text-base leading-6">
              <dt className="text-muted-foreground">{t("chain.request")}</dt>
              <dd>{t("chainValue.request", { amount: state.threshold })}</dd>
              <dt className="text-muted-foreground">{t("chain.plan")}</dt>
              <dd>{t("chainValue.plan")}</dd>
              <dt className="text-muted-foreground">{t("chain.change")}</dt>
              <dd>{t("chainValue.change")}</dd>
              <dt className="text-muted-foreground">{t("chain.evidence")}</dt>
              <dd>
                <span className="block">{t("chainValue.evidenceOld")}</span>
                {changed ? <span className="block">{t("chainValue.evidenceNew", { count: state.edge ? 1 : 0 })}</span> : null}
              </dd>
              <dt className="text-muted-foreground">{t("chain.qa")}</dt>
              <dd className="font-medium">
                <span role="status" data-testid="delivery-decision" data-decision={decision}>{t(`decision.${decision}`)}</span>
              </dd>
            </dl>
          </section>
          <section aria-labelledby="try-why" className="rounded-md border bg-muted p-4">
            <h3 id="try-why" className="text-base font-semibold">{t("why.title")}</h3>
            <p className="mt-1 text-base leading-7 text-muted-foreground">{t("why.body")}</p>
          </section>
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <Button className="min-h-11" onClick={() => dispatch({ type: "change" })} disabled={changed} data-testid="delivery-change">
              {t("change")}
            </Button>
            <Button variant="outline" className="min-h-11" onClick={() => dispatch({ type: "reset" })} data-testid="delivery-reset">
              <RotateCcw aria-hidden="true" />{t("reset")}
            </Button>
          </div>
          <section aria-labelledby="try-criteria" className="flex flex-col gap-3">
            <h3 id="try-criteria" className="text-lg font-semibold">{t("criteria.label")}</h3>
            <ol className="flex flex-col gap-3">
              {criteriaOf(state).map(({ id, status, evidence }) => {
                const { icon: Icon, className } = STATUS_STYLE[status];
                return (
                  <li key={id} className="flex flex-col gap-2 rounded-md border p-3" data-testid={`criterion-${id}`} data-status={status}>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <p className="min-w-0 text-base leading-6">{t(`criteria.text.${id}`, { amount: state.threshold })}</p>
                      <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${className}`} data-testid={`status-${id}`}>
                        <Icon className="size-3" aria-hidden="true" />{t(`criteria.status.${status}`)}
                      </span>
                    </div>
                    {status === "waived" ? (
                      <p className="text-sm leading-6 text-muted-foreground">{t("criteria.waiver")}</p>
                    ) : (
                      <ul className="text-sm leading-6 text-muted-foreground">
                        {evidence.map((entry) => (
                          <li key={entry.version}>
                            {t("criteria.evidenceLine", { version: entry.version, amount: entry.amount, result: t(`criteria.result.${entry.result}`) })}
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                );
              })}
            </ol>
          </section>
          <section aria-labelledby="try-edge" className="flex flex-col gap-3">
            <h3 id="try-edge" className="text-lg font-semibold">{t("edge.title")}</h3>
            <div className="flex flex-wrap gap-3">
              <Button variant="outline" className="min-h-11" disabled={!changed} onClick={() => dispatch({ type: "edge", result: "passed" })} data-testid="delivery-edge-pass">
                <CircleCheck aria-hidden="true" />{t("edge.pass")}
              </Button>
              <Button variant="outline" className="min-h-11" disabled={!changed} onClick={() => dispatch({ type: "edge", result: "failed" })} data-testid="delivery-edge-fail">
                <Ban aria-hidden="true" />{t("edge.fail")}
              </Button>
            </div>
            {changed ? null : <p className="text-sm text-muted-foreground">{t("edge.locked")}</p>}
          </section>
          <div aria-live="polite" className="flex flex-col gap-1 text-base leading-6" data-testid="delivery-handoff">
            {blocking.length === 0 ? (
              <p className="font-medium text-success">{t("handoff.ready")}</p>
            ) : (
              <>
                <p className="font-medium">{t("handoff.blocked")}</p>
                <ul className="list-disc pl-5">
                  {blocking.map((id) => (
                    <li key={id}>{t(`criteria.text.${id}`, { amount: state.threshold })}</li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
