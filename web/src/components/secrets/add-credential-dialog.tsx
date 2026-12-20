"use client";

import { useQuery } from "@tanstack/react-query";
import { FileKey, KeyRound, LockKeyhole, Sparkles } from "lucide-react";
import { useTranslations } from "next-intl";
import { type FormEvent, type ReactNode, useId, useMemo, useState } from "react";

import type { Notice } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { browserApi } from "@/lib/api/browser";
import { projectsQuery } from "@/lib/queries";

import { usePutSecret, useSecretFailure } from "./hooks";
import { emptySecretForm, secretBody, type SecretField, type SecretForm, secretProblems } from "./model";

export const ADD_STEPS = ["kind", "value", "where"] as const;
export type AddStep = (typeof ADD_STEPS)[number];
export type AddKind = "claude" | "providerKey" | "secret" | "other";

const KINDS: { kind: AddKind; icon: typeof KeyRound; testId: string }[] = [
  { kind: "claude", icon: Sparkles, testId: "accounts-add-claude" },
  { kind: "providerKey", icon: KeyRound, testId: "accounts-add-model" },
  { kind: "secret", icon: LockKeyhole, testId: "add-credential-secret" },
  { kind: "other", icon: FileKey, testId: "accounts-add-secret" },
];
const VALUE_FIELDS: readonly SecretField[] = ["name", "envVar", "value"];
const WHERE_FIELDS: readonly SecretField[] = ["projects", "expires"];

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  taken: readonly string[];
  onClaude: () => void;
  onProviderKey: () => void;
  onOther: () => void;
  onSaved: (notice: Notice) => void;
};

function Field({ id, label, problem, children }: { id: string; label: string; problem: string | null; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      {children}
      {problem ? (
        <p className="text-xs text-danger" role="alert">
          {problem}
        </p>
      ) : null}
    </div>
  );
}

function AddFlow({ onOpenChange, taken, onClaude, onProviderKey, onOther, onSaved }: Omit<Props, "open">) {
  const t = useTranslations("secrets.add");
  const tProblem = useTranslations("secrets.form.problems");
  const ids = useId();
  const write = usePutSecret();
  const failure = useSecretFailure();
  const projects = useQuery(projectsQuery(browserApi));
  const [step, setStep] = useState<AddStep>("kind");
  const [form, setForm] = useState<SecretForm>(emptySecretForm);
  const [shown, setShown] = useState<ReadonlySet<SecretField>>(new Set());
  const [now] = useState(() => Date.now());
  const choices = useMemo(
    () => (projects.data ?? []).filter((project) => ["writer", "admin"].includes(project.role ?? "")).map((project) => project.name).sort(),
    [projects.data],
  );
  const problems = secretProblems(form, { adding: true, taken, now });
  const problem = (field: SecretField) => (shown.has(field) && problems[field] ? tProblem(problems[field]) : null);
  const set = (patch: Partial<SecretForm>) => setForm((current) => ({ ...current, ...patch }));
  const pick = (kind: AddKind) => {
    if (kind === "secret") return setStep("value");
    onOpenChange(false);
    if (kind === "claude") onClaude();
    else if (kind === "providerKey") onProviderKey();
    else onOther();
  };
  const advance = (fields: readonly SecretField[], next: () => void) => {
    setShown(new Set(fields));
    if (fields.every((field) => !problems[field])) next();
  };
  const save = async () => {
    const written = await write.put(form.name, secretBody(form));
    if (!written) return;
    onSaved({ tone: "success", text: t("saved", { name: form.name }) });
    onOpenChange(false);
  };
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (step === "value") advance(VALUE_FIELDS, () => setStep("where"));
    else if (step === "where") advance(WHERE_FIELDS, () => void save());
  };
  const variable = form.envVar.trim() || t("theVariable");
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-5" noValidate data-testid="add-credential" data-step={step}>
      <DialogHeader>
        <DialogTitle>{t("title")}</DialogTitle>
        <ol className="flex gap-3 text-xs text-muted-foreground" aria-label={t("steps")}>
          {ADD_STEPS.map((item, index) => (
            <li key={item} aria-current={item === step ? "step" : undefined} className={item === step ? "font-semibold text-foreground" : undefined}>
              {t("stepLabel", { number: index + 1, name: t(`step.${item}`) })}
            </li>
          ))}
        </ol>
      </DialogHeader>
      {step === "kind" ? (
        <div className="grid gap-2 sm:grid-cols-2">
          {KINDS.map(({ kind, icon: Icon, testId }) => (
            <Button key={kind} type="button" variant="outline" className="h-auto flex-col gap-1.5 py-4" onClick={() => pick(kind)} data-testid={testId}>
              <Icon aria-hidden="true" />
              {t(`kind.${kind}`)}
            </Button>
          ))}
        </div>
      ) : null}
      {step === "value" ? (
        <div className="flex flex-col gap-4">
          <Field id={`${ids}-name`} label={t("name")} problem={problem("name")}>
            <Input id={`${ids}-name`} className="font-mono" value={form.name} onChange={(event) => set({ name: event.target.value.trim() })} autoComplete="off" data-testid="add-credential-name" />
          </Field>
          <Field id={`${ids}-var`} label={t("variable")} problem={problem("envVar")}>
            <Input id={`${ids}-var`} className="font-mono" value={form.envVar} onChange={(event) => set({ envVar: event.target.value })} autoComplete="off" data-testid="add-credential-variable" />
          </Field>
          <Field id={`${ids}-value`} label={t("value")} problem={problem("value")}>
            <Input id={`${ids}-value`} type="password" value={form.value} onChange={(event) => set({ value: event.target.value })} autoComplete="off" data-testid="add-credential-value" />
          </Field>
        </div>
      ) : null}
      {step === "where" ? (
        <div className="flex flex-col gap-4">
          <fieldset className="flex flex-col gap-2" data-testid="add-credential-projects">
            <legend className="mb-1.5 text-sm font-medium">{t("projects")}</legend>
            {choices.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("noProjects")}</p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2">
                {choices.map((name) => (
                  <label key={name} className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={form.projects.includes(name)}
                      onChange={(event) => set({ projects: event.target.checked ? [...form.projects, name] : form.projects.filter((item) => item !== name) })}
                    />
                    {name}
                  </label>
                ))}
              </div>
            )}
            {problem("projects") ? (
              <p className="text-xs text-danger" role="alert">
                {problem("projects")}
              </p>
            ) : null}
          </fieldset>
          <p className="rounded-md border bg-muted/40 px-3 py-2 text-sm" data-testid="add-credential-where">
            {form.projects.length > 0 ? t("runsGet", { variable, projects: form.projects.join(", ") }) : t("pickProjects", { variable })}
          </p>
          <Field id={`${ids}-ends`} label={t("ends")} problem={problem("expires")}>
            <Input id={`${ids}-ends`} type="date" className="w-48" value={form.expires} onChange={(event) => set({ expires: event.target.value })} data-testid="add-credential-ends" />
          </Field>
          {write.error ? (
            <p className="text-sm text-danger" role="alert">
              {failure(write.error).text}
            </p>
          ) : null}
        </div>
      ) : null}
      <DialogFooter>
        {step === "kind" ? null : (
          <Button type="button" variant="ghost" onClick={() => setStep(step === "where" ? "value" : "kind")} disabled={write.pending}>
            {t("previous")}
          </Button>
        )}
        <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={write.pending}>
          {t("cancel")}
        </Button>
        {step === "kind" ? null : (
          <Button type="submit" busy={write.pending} data-testid="add-credential-next">
            {step === "where" ? t("save") : t("next")}
          </Button>
        )}
      </DialogFooter>
    </form>
  );
}

export function AddCredentialDialog({ open, ...props }: Props) {
  return (
    <Dialog open={open} onOpenChange={props.onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col overflow-y-auto sm:max-w-xl">{open ? <AddFlow {...props} /> : null}</DialogContent>
    </Dialog>
  );
}
