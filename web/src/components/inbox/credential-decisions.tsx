"use client";

import { KeyRound, LockKeyhole, ShieldAlert } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { type ReactNode, useState } from "react";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { browserApi } from "@/lib/api/browser";
import { cn } from "@/lib/utils";

import {
  type CredentialRequest,
  credentialOption,
  credentialRequest,
  footWords,
  givesValue,
  grantsAccount,
  MAX_SECRET_BYTES,
  sendWords,
  type ValueProblem,
  valueProblem,
} from "./credential-model";
import { type AnswerHandlers, useAnswerEffects } from "./hooks";
import { answerBody, isHubDecision } from "./model";
import { type AnswerRequest, answerDecision, type Decision } from "./queries";

const code = (chunks: ReactNode) => <span className="font-mono text-[0.92em] text-foreground [overflow-wrap:anywhere]">{chunks}</span>;

function secretName(request: CredentialRequest): string {
  return request.secret_name ?? (request.env_var ?? "").toLowerCase().replaceAll("_", "-");
}

function useAnswerWithSecret(decision: Pick<Decision, "id" | "project" | "plan_id">, handlers: AnswerHandlers = {}) {
  const effects = useAnswerEffects(decision, handlers);
  const [pending, setPending] = useState(false);
  const send = async (body: AnswerRequest & { secret: string }): Promise<boolean> => {
    setPending(true);
    try {
      effects.answered(await answerDecision(browserApi(), decision.project, decision.id, body));
      return true;
    } catch (error) {
      await effects.failed(error);
      return false;
    } finally {
      setPending(false);
      await effects.settled();
    }
  };
  return { send, pending };
}

function valueField(ids: string): HTMLInputElement | null {
  const found = document.getElementById(`${ids}-secret`);
  return found instanceof HTMLInputElement ? found : null;
}

export function useCredentialAnswer(decision: Decision, handlers: AnswerHandlers, ids: string) {
  const t = useTranslations("inbox.credential");
  const request = credentialRequest(decision);
  const [problem, setProblem] = useState<ValueProblem>(null);
  // The field is emptied as the answer goes; after a refusal it says to paste the value again.
  const [forgotten, setForgotten] = useState(false);
  const write = useAnswerWithSecret(decision, handlers);
  return {
    request,
    initial: credentialOption(decision),
    problem,
    forgotten,
    pending: write.pending,
    typed: () => {
      setProblem(null);
      setForgotten(false);
    },
    label: (option: string | null): string | null => {
      const words = request ? sendWords(option) : null;
      return words ? t(words) : null;
    },
    blocks: (option: string | null, text: string): boolean => {
      if (!request?.env_var) return false;
      const found = valueProblem(option, valueField(ids)?.value ?? "", text.trim());
      setProblem(found);
      if (found) valueField(ids)?.focus();
      return found !== null;
    },
    send: (option: string | null, text: string): boolean => {
      const field = valueField(ids);
      if (!request?.env_var || !givesValue(option) || !field) return false;
      const secret = field.value;
      field.value = "";
      setForgotten(false);
      void write.send({ ...answerBody(option, text), secret }).then((answered) => setForgotten(!answered));
      return true;
    },
  };
}

export type CredentialAnswer = ReturnType<typeof useCredentialAnswer>;

export type CredentialForm = { decision: Decision; ids: string; option: string | null; parked: boolean; credential: CredentialAnswer };

export function CredentialNeeds({ decision, text }: { decision: Decision; text: string }) {
  const t = useTranslations("inbox.credential");
  const request = credentialRequest(decision);
  if (!request) return null;
  const words = request.env_var && request.hub_account ? "asksBoth" : request.env_var ? "asksValue" : "asksAccount";
  return (
    <div className="flex min-w-0 items-start gap-2.5" data-testid="decision-credential-needs">
      <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <p className={cn("min-w-0 text-pretty text-foreground [overflow-wrap:anywhere]", text)}>
        {t.rich(words, { name: request.env_var ?? "", secret: secretName(request), owner: decision.owner, code })}
      </p>
    </div>
  );
}

export function CredentialFields({ form, screen = false }: { form: CredentialForm; screen?: boolean }) {
  const t = useTranslations("inbox.credential");
  const format = useFormatter();
  const { decision, ids, option, credential } = form;
  const request = credential.request;
  const variable = request?.env_var && givesValue(option) ? request.env_var : null;
  const account = Boolean(request?.hub_account) && grantsAccount(option);
  if (!request || (!variable && !account)) return null;
  const field = `${ids}-secret`;
  const describedBy = [`${field}-hint`, credential.problem ? `${field}-problem` : null, credential.forgotten ? `${field}-forgotten` : null];
  return (
    <div className="flex min-w-0 flex-col gap-3" data-testid="credential-fields">
      {variable ? (
        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor={field} className={cn("font-medium text-muted-foreground", screen ? "text-sm" : "text-xs")}>
            {t.rich("value", { name: variable, code })}
          </Label>
          <div className="relative">
            <LockKeyhole className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
            <Input
              id={field}
              type="password"
              defaultValue=""
              onChange={credential.typed}
              autoComplete="off"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              className={cn("pl-8 font-mono", screen ? "h-11 text-base md:text-base" : "md:h-9 md:text-[13px]")}
              aria-invalid={credential.problem ? true : undefined}
              aria-describedby={describedBy.filter(Boolean).join(" ")}
              aria-required="true"
              data-1p-ignore="true"
              data-lpignore="true"
              data-bwignore="true"
              data-form-type="other"
              data-testid="credential-value"
            />
          </div>
          <p id={`${field}-hint`} className="text-xs text-pretty text-muted-foreground" data-testid="credential-value-hint">
            {t.rich("valueHint", { secret: secretName(request), project: decision.project, code })}
          </p>
          {credential.problem ? (
            <p id={`${field}-problem`} className="text-sm font-medium text-danger" role="alert" data-testid="credential-value-problem">
              {t(`problem.${credential.problem}`, { name: variable, max: format.number(MAX_SECRET_BYTES) })}
            </p>
          ) : null}
          {credential.forgotten ? (
            <p id={`${field}-forgotten`} className="text-xs text-pretty text-muted-foreground" data-testid="credential-value-forgotten">
              {t("forgotten")}
            </p>
          ) : null}
        </div>
      ) : null}
      {account ? (
        <p
          className="flex items-start gap-2.5 rounded-md border border-attention/20 bg-attention-soft px-3 py-2.5 text-[13px] leading-[19px] text-attention"
          data-testid="credential-account-note"
        >
          <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span className="text-pretty">{t("accountNote")}</span>
        </p>
      ) : null}
    </div>
  );
}

export function AnswerHint({ form, className }: { form: CredentialForm; className?: string }) {
  const t = useTranslations("inbox.answer");
  const tCredential = useTranslations("inbox.credential");
  const words = form.credential.request ? footWords(form.option) : null;
  return (
    <p className={cn("text-xs text-pretty text-fg-subtle", className)} data-testid="decision-form-hint">
      {words ? tCredential(words) : isHubDecision(form.decision) ? t("footHub") : form.parked ? t("footParked") : t("foot")}
    </p>
  );
}
