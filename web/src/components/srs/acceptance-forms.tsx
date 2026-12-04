"use client";

import { CircleCheck, CircleSlash, Plus, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { type FormEvent, useId, useRef, useState } from "react";

import { InlineError, useWriteFailure, type WriteFailure } from "@/components/feedback/notice";
import { notify } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { browserApi } from "@/lib/api/browser";

import { recordAcceptance, waiveAcceptance } from "./acceptance-api";
import {
  type EvidenceDraft,
  evidenceBody,
  evidenceInvalid,
  EVIDENCE_KINDS,
  MAX_ENVIRONMENT_CHARS,
  MAX_EVIDENCE,
  MAX_NOTE_CHARS,
  MAX_REF_CHARS,
} from "./acceptance-model";
import { signInAgainOn401 } from "./hooks";

export type FormTarget = { project: string; slug: string; ref: string; criterion: string; version: number };

/** Writes `work` and reports: the toast on success, the refusal under the form otherwise (a 401 goes to sign in). */
function useSubmit(done: () => Promise<void>, close: () => void) {
  const failure = useWriteFailure();
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<WriteFailure | null>(null);
  const submit = async (work: () => Promise<unknown>, success: string) => {
    if (busy) return;
    setBusy(true);
    setRefused(null);
    try {
      await work();
      await done();
      notify({ tone: "success", text: success });
      close();
    } catch (error) {
      signInAgainOn401(error);
      setRefused(failure(error));
    } finally {
      setBusy(false);
    }
  };
  return { busy, refused, submit };
}

/** One line of evidence: its kind and what names it, with the button that drops the line. */
function EvidenceLine({
  draft,
  index,
  onChange,
  onRemove,
  removable,
  invalid,
}: {
  draft: EvidenceDraft;
  index: number;
  onChange: (next: EvidenceDraft) => void;
  onRemove: () => void;
  removable: boolean;
  invalid: boolean;
}) {
  const t = useTranslations("srs.acceptance");
  const ids = useId();
  return (
    <div className="grid grid-cols-[minmax(0,8.5rem)_minmax(0,1fr)_auto] items-start gap-2 max-sm:grid-cols-[minmax(0,1fr)_auto]" data-testid="acceptance-evidence-line">
      <NativeSelect
        aria-label={t("kind", { n: index + 1 })}
        value={draft.kind}
        onChange={(event) => onChange({ ...draft, kind: event.target.value as EvidenceDraft["kind"] })}
        className="max-sm:col-span-1"
      >
        {EVIDENCE_KINDS.map((kind) => (
          <option key={kind} value={kind}>
            {t(`kinds.${kind}`)}
          </option>
        ))}
      </NativeSelect>
      <Input
        id={`${ids}-ref`}
        aria-label={t(`refs.${draft.kind}`)}
        placeholder={t(`refs.${draft.kind}`)}
        value={draft.ref}
        maxLength={MAX_REF_CHARS}
        inputMode={draft.kind === "url" ? "url" : "numeric"}
        onChange={(event) => onChange({ ...draft, ref: event.target.value })}
        aria-invalid={invalid || undefined}
        className="max-sm:col-span-2 max-sm:row-start-2"
        data-testid="acceptance-evidence-ref"
      />
      <Button type="button" variant="ghost" size="icon" onClick={onRemove} disabled={!removable} aria-label={t("removeEvidence", { n: index + 1 })} className="max-sm:col-start-2 max-sm:row-start-1">
        <X aria-hidden="true" />
      </Button>
    </div>
  );
}

/** A writer's result for a criterion: passed or failed, at least one piece of evidence and where it was checked. */
export function RecordForm({ target, done, close }: { target: FormTarget; done: () => Promise<void>; close: () => void }) {
  const t = useTranslations("srs.acceptance");
  const ids = useId();
  const next = useRef(1);
  const { busy, refused, submit } = useSubmit(done, close);
  const [outcome, setOutcome] = useState<"passed" | "failed">("passed");
  const [drafts, setDrafts] = useState<EvidenceDraft[]>([{ id: 0, kind: "url", ref: "" }]);
  const [environment, setEnvironment] = useState("");
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const noEvidence = evidenceBody(drafts).length === 0;
  const badEvidence = evidenceInvalid(drafts);
  const noEnvironment = !environment.trim();

  const send = (event: FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (noEvidence || badEvidence || noEnvironment) return;
    const { project, slug, ref, criterion, version } = target;
    void submit(
      () => recordAcceptance(browserApi(), { project, slug, ref, criterion }, { outcome, evidence: evidenceBody(drafts), environment: environment.trim(), note: note.trim(), version }),
      t("recorded", { id: criterion }),
    );
  };
  const change = (draft: EvidenceDraft) => setDrafts((all) => all.map((line) => (line.id === draft.id ? draft : line)));

  return (
    <form onSubmit={send} noValidate className="flex min-w-0 flex-col gap-4 rounded-md border bg-surface-sunken p-4" aria-label={t("recordTitle", { id: target.criterion })} data-testid="acceptance-record-form">
      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1.5 text-sm font-medium">{t("outcome")}</legend>
        <RadioGroup value={outcome} onValueChange={(value) => setOutcome(value === "failed" ? "failed" : "passed")} className="grid-cols-2 gap-2" name="outcome" data-testid="acceptance-outcome">
          {(["passed", "failed"] as const).map((value) => (
            <Label key={value} htmlFor={`${ids}-${value}`} className="flex min-h-9 cursor-pointer items-center gap-2 rounded-md border bg-card px-3 py-2 font-normal has-data-checked:border-brand/40 has-data-checked:bg-surface-selected max-md:min-h-11">
              <RadioGroupItem id={`${ids}-${value}`} value={value} data-testid={`acceptance-outcome-${value}`} />
              {t(`outcomes.${value}`)}
            </Label>
          ))}
        </RadioGroup>
      </fieldset>
      <fieldset className="flex min-w-0 flex-col gap-2">
        <legend className="mb-1.5 text-sm font-medium">{t("evidence")}</legend>
        {drafts.map((draft, index) => (
          <EvidenceLine
            key={draft.id}
            draft={draft}
            index={index}
            onChange={change}
            onRemove={() => setDrafts((all) => all.filter((line) => line.id !== draft.id))}
            removable={drafts.length > 1}
            invalid={tried && evidenceInvalid([draft])}
          />
        ))}
        {tried && noEvidence ? (
          <p className="text-xs font-medium text-danger" role="alert">
            {t("evidenceMissing")}
          </p>
        ) : null}
        {tried && badEvidence ? (
          <p className="text-xs font-medium text-danger" role="alert">
            {t("evidenceInvalid")}
          </p>
        ) : null}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="self-start"
          disabled={drafts.length >= MAX_EVIDENCE}
          onClick={() => setDrafts((all) => [...all, { id: next.current++, kind: "url", ref: "" }])}
        >
          <Plus aria-hidden="true" />
          {t("addEvidence")}
        </Button>
      </fieldset>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${ids}-env`}>{t("environment")}</Label>
        <Input id={`${ids}-env`} value={environment} maxLength={MAX_ENVIRONMENT_CHARS} onChange={(event) => setEnvironment(event.target.value)} aria-invalid={(tried && noEnvironment) || undefined} data-testid="acceptance-environment" />
        {tried && noEnvironment ? (
          <p className="text-xs font-medium text-danger" role="alert">
            {t("environmentMissing")}
          </p>
        ) : null}
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${ids}-note`}>{t("note")}</Label>
        <Textarea id={`${ids}-note`} value={note} rows={3} maxLength={MAX_NOTE_CHARS} onChange={(event) => setNote(event.target.value)} data-testid="acceptance-note" />
      </div>
      {refused ? <InlineError text={refused.text} detail={refused.detail} requestId={refused.requestId} /> : null}
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="secondary" onClick={close}>
          {t("cancel")}
        </Button>
        <Button type="submit" busy={busy} data-testid="acceptance-record-submit">
          <CircleCheck aria-hidden="true" />
          {busy ? t("saving") : t("save")}
        </Button>
      </div>
    </form>
  );
}

/** A writer's waiver of a criterion for this version, with the reason. */
export function WaiveForm({ target, done, close }: { target: FormTarget; done: () => Promise<void>; close: () => void }) {
  const t = useTranslations("srs.acceptance");
  const ids = useId();
  const { busy, refused, submit } = useSubmit(done, close);
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);
  const missing = !reason.trim();
  const send = (event: FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (missing) return;
    const { project, slug, ref, criterion, version } = target;
    void submit(() => waiveAcceptance(browserApi(), { project, slug, ref, criterion }, version, reason.trim()), t("waived", { id: criterion }));
  };
  return (
    <form onSubmit={send} noValidate className="flex min-w-0 flex-col gap-4 rounded-md border bg-surface-sunken p-4" aria-label={t("waiveTitle", { id: target.criterion })} data-testid="acceptance-waive-form">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${ids}-reason`}>{t("reason")}</Label>
        <Textarea id={`${ids}-reason`} value={reason} rows={3} maxLength={MAX_NOTE_CHARS} onChange={(event) => setReason(event.target.value)} aria-invalid={(tried && missing) || undefined} data-testid="acceptance-reason" />
        {tried && missing ? (
          <p className="text-xs font-medium text-danger" role="alert">
            {t("reasonMissing")}
          </p>
        ) : null}
      </div>
      {refused ? <InlineError text={refused.text} detail={refused.detail} requestId={refused.requestId} /> : null}
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="secondary" onClick={close}>
          {t("cancel")}
        </Button>
        <Button type="submit" busy={busy} data-testid="acceptance-waive-submit">
          <CircleSlash aria-hidden="true" />
          {busy ? t("saving") : t("waiveSubmit")}
        </Button>
      </div>
    </form>
  );
}
