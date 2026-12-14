"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Forward } from "lucide-react";
import { useTranslations } from "next-intl";
import { type FormEvent, useId, useState } from "react";

import { useWriteFailure } from "@/components/feedback/notice";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { queryKeys } from "@/lib/queries";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { browserApi } from "@/lib/api/browser";

import { type Decision, decisionKeys, forwardDecision, forwardTargetsQuery, inboxKeys } from "./queries";

function ForwardForm({ decision, onDone }: { decision: Decision; onDone: () => void }) {
  const t = useTranslations("inbox.decision.forward");
  const ids = useId();
  const queryClient = useQueryClient();
  const failure = useWriteFailure();
  const targets = useQuery(forwardTargetsQuery(browserApi, decision.project, decision.id));
  const [to, setTo] = useState("");
  const [note, setNote] = useState("");
  const chosen = to || targets.data?.[0]?.login || "";
  const pass = useMutation({
    mutationFn: () => forwardDecision(browserApi(), decision.project, decision.id, { to: chosen, ...(note.trim() ? { note: note.trim() } : {}) }),
    onSuccess: (passed) => {
      notify({ tone: "success", text: t("done", { id: passed.id, login: passed.asked_of }) });
      onDone();
    },
    onError: (error) => notifyFailure(t("failed"), failure(error)),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: decisionKeys(decision.project).all }),
        queryClient.invalidateQueries({ queryKey: inboxKeys.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.overview }),
      ]),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (chosen) pass.mutate();
  };
  if (targets.isPending) return <p className="text-sm text-muted-foreground">{t("loading")}</p>;
  if (!targets.data?.length) return <p className="text-sm text-muted-foreground" data-testid="decision-forward-none">{t("none")}</p>;
  return (
    <form onSubmit={submit} className="flex flex-col gap-3" data-testid="decision-forward-form">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${ids}-to`}>{t("to")}</Label>
        <NativeSelect id={`${ids}-to`} value={chosen} onChange={(event) => setTo(event.target.value)} className="w-full" data-testid="decision-forward-to">
          {targets.data.map((target) => (
            <NativeSelectOption key={target.login} value={target.login}>
              {target.login}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${ids}-note`}>{t("note")}</Label>
        <Textarea id={`${ids}-note`} value={note} maxLength={1000} onChange={(event) => setNote(event.target.value)} rows={3} />
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onDone}>
          {t("cancel")}
        </Button>
        <Button type="submit" disabled={!chosen || pass.isPending} aria-busy={pass.isPending || undefined} data-testid="decision-forward-submit">
          {t("submit")}
        </Button>
      </DialogFooter>
    </form>
  );
}

export function ForwardButton({ decision }: { decision: Decision }) {
  const t = useTranslations("inbox.decision.forward");
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => setOpen(true)} data-testid="decision-forward">
        <Forward aria-hidden="true" />
        {t("button")}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("title", { id: decision.id })}</DialogTitle>
            <DialogDescription>{t("consequence")}</DialogDescription>
          </DialogHeader>
          {open ? <ForwardForm decision={decision} onDone={() => setOpen(false)} /> : null}
        </DialogContent>
      </Dialog>
    </>
  );
}
