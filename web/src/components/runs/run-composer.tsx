"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, CircleCheck } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { type FormEvent, type ReactNode, use, useEffect, useId, useRef, useState } from "react";

import { InlineError, type WriteFailure } from "@/components/admin/notice";
import { AttachButton, AttachmentTray, FileDropFrame, pastedFiles, useFileDrop } from "@/components/data/attachments";
import { shortcutText } from "@/components/shell/shortcuts";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { FilesNotReady, useAttachments } from "@/hooks/use-attachments";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { runUploadBase } from "@/lib/attachments";
import { LOGIN_PATH } from "@/lib/config";
import { isSendShortcut, useModifierKey } from "@/lib/keyboard";
import { cn } from "@/lib/utils";

import { useRunFailure } from "./hooks";
import { InsertContext } from "./composer-insert";
import { MAX_MESSAGE_BYTES, type Run, runHref, runKeys, type RunChat, type RunMessage, sendRunMessage } from "./queries";
import { utf8Bytes } from "./run-model";

const COUNT_FROM = 0.75;

export function RunComposer({
  run,
  to = null,
  toMainAgent = false,
  followUp = false,
}: {
  run: Pick<Run, "project" | "id"> & Partial<Pick<Run, "mode" | "worker" | "state">>;
  to?: string | null;
  toMainAgent?: boolean;
  followUp?: boolean;
}) {
  if (followUp) return <FollowUpComposer run={run} />;
  return <AgentComposer run={run} to={to} toMainAgent={toMainAgent} />;
}

function AgentComposer({ run, to, toMainAgent }: { run: Pick<Run, "project" | "id"> & Partial<Pick<Run, "mode" | "worker" | "state">>; to: string | null; toMainAgent: boolean }) {
  const t = useTranslations("runs.detail.composer");
  const format = useFormatter();
  const interactive = run.state === "interactive" || run.mode === "interactive";
  const where = run.worker ? t(interactive ? "interactiveOn" : "headlessOn", { worker: run.worker }) : t(interactive ? "interactive" : "headless");
  return (
    <FileDropFrame className="rounded-md" data-testid="run-composer-drop">
      <MessageForm
        project={run.project}
        runId={run.id}
        rows={2}
        className="pt-2"
        testIds={{ form: "run-composer", text: "run-composer-text", send: "run-composer-send", sent: "run-composer-sent", problem: "run-composer-problem", hint: "run-composer-hint" }}
        texts={{
          label: to || toMainAgent ? t("labelMain") : t("label"),
          placeholder: to ? t("placeholderMain", { name: to }) : toMainAgent ? t("placeholderToMain") : t("placeholder"),
          hint: to ? `${t("toMain", { name: to })} ${where}` : toMainAgent ? `${t("toMainAgent")} ${where}` : where,
          send: t("send"),
          sending: t("sending"),
          sent: t("sent"),
          blank: t("blank"),
          long: t("long", { max: format.number(MAX_MESSAGE_BYTES) }),
          bytes: (count) => t("bytes", { count: format.number(count), max: format.number(MAX_MESSAGE_BYTES) }),
          conflict: t("conflict"),
        }}
      />
    </FileDropFrame>
  );
}

function FollowUpComposer({ run }: { run: Pick<Run, "project" | "id"> }) {
  const t = useTranslations("runs.detail.followUp");
  const format = useFormatter();
  const said = (message: RunMessage) => {
    const outcome = message.follow_up;
    const text =
      outcome?.outcome === "reopened"
        ? t("sentReopened", { id: message.run_id, worker: outcome.worker ?? "" })
        : t("sentFresh", { id: message.run_id, reason: outcome?.reason ?? "" });
    return (
      <Link href={runHref(run.project, message.run_id)} className="underline-offset-4 hover:underline">
        {text}
      </Link>
    );
  };
  return (
    <FileDropFrame className="rounded-md" data-testid="run-composer-drop">
      <MessageForm
        project={run.project}
        runId={run.id}
        rows={2}
        className="pt-2"
        refresh
        sentText={said}
        testIds={{ form: "run-follow-up", text: "run-follow-up-text", send: "run-follow-up-send", sent: "run-follow-up-sent", problem: "run-follow-up-problem", hint: "run-follow-up-hint" }}
        texts={{
          label: t("label"),
          placeholder: t("placeholder"),
          hint: t("hint"),
          send: t("send"),
          sending: t("sending"),
          sent: t("sent"),
          blank: t("blank"),
          long: t("long", { max: format.number(MAX_MESSAGE_BYTES) }),
          bytes: (count) => t("bytes", { count: format.number(count), max: format.number(MAX_MESSAGE_BYTES) }),
          conflict: t("conflict"),
        }}
      />
    </FileDropFrame>
  );
}

export function ChatReply({ project, chat }: { project: string; chat: RunChat }) {
  const t = useTranslations("runs.author.chat.reply");
  const format = useFormatter();
  return (
    <MessageForm
      project={project}
      runId={chat.run_id}
      rows={3}
      className="border-t px-4 pt-3 pb-4"
      refresh
      testIds={{ form: "run-chat-reply", text: "run-chat-reply-text", send: "run-chat-send", sent: "run-chat-reply-sent", problem: "run-chat-reply-problem" }}
      texts={{
        label: t("label"),
        placeholder: chat.status === "waiting" ? t("placeholderWaiting") : t("placeholderWorking"),
        hint: chat.status === "waiting" ? (chat.state === "parked" ? t("hintParked") : t("hintWaiting")) : t("hintWorking"),
        send: t("send"),
        sending: t("sending"),
        sent: t("sent"),
        blank: t("blank"),
        long: t("long", { max: format.number(MAX_MESSAGE_BYTES) }),
        bytes: (count) => t("bytes", { count: format.number(count), max: format.number(MAX_MESSAGE_BYTES) }),
        conflict: t("conflict"),
      }}
    />
  );
}

type Texts = Record<"label" | "placeholder" | "hint" | "send" | "sending" | "sent" | "blank" | "long" | "conflict", string> & { bytes: (count: number) => string };
type TestIds = { form: string; text: string; send: string; sent: string; problem: string; hint?: string };

function MessageForm({
  project,
  runId,
  rows,
  className,
  refresh = false,
  testIds,
  texts,
  sentText,
}: {
  project: string;
  runId: number;
  rows: number;
  className: string;
  refresh?: boolean;
  testIds: TestIds;
  texts: Texts;
  sentText?: (message: RunMessage) => ReactNode;
}) {
  const tFiles = useTranslations("attachments");
  const ids = useId();
  const failure = useRunFailure();
  const modifier = useModifierKey();
  const queryClient = useQueryClient();
  const files = useAttachments(runUploadBase(project, runId));
  useFileDrop(files.add);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<"blank" | "long" | "files" | null>(null);
  const [error, setError] = useState<WriteFailure | null>(null);
  const [sent, setSent] = useState(false);
  const [answer, setAnswer] = useState<RunMessage | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  // A click on a diff's line number puts "File: path, Line: N" here, on a line of its own (composer-insert.tsx).
  const register = use(InsertContext)?.register;
  useEffect(() => {
    if (!register) return;
    register((line) => {
      setText((current) => (current.trim() ? `${current.trimEnd()}\n${line}\n` : `${line}\n`));
      setProblem(null);
      setSent(false);
      field.current?.focus();
    });
    return () => register(null);
  }, [register]);
  const send = useMutation({
    mutationFn: async (message: string) => sendRunMessage(browserApi(), project, runId, message, await files.settled()),
    onError: (cause) => {
      if (cause instanceof FilesNotReady) return setProblem("files");
      if (isApiError(cause) && cause.kind === "unauthorized") window.location.assign(LOGIN_PATH);
      setError(failure(cause, texts.conflict));
    },
    onSuccess: (message) => {
      setAnswer(message);
      setText("");
      files.clear();
      setSent(true);
    },
    onSettled: () => (refresh ? queryClient.invalidateQueries({ queryKey: runKeys.all(project) }) : undefined),
  });
  const bytes = utf8Bytes(text);
  const long = bytes > MAX_MESSAGE_BYTES;

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (send.isPending) return;
    setSent(false);
    setError(null);
    if (!text.trim() && files.count === 0) return setProblem("blank");
    if (long) return setProblem("long");
    setProblem(null);
    send.mutate(text);
  };

  const describedBy = [`${ids}-hint`, problem ? `${ids}-problem` : null].filter(Boolean).join(" ");
  return (
    <form onSubmit={submit} noValidate className={cn("flex flex-col gap-2", className)} aria-busy={send.isPending || undefined} data-testid={testIds.form}>
      <div
        className={cn(
          "rounded-md border border-input bg-card transition-[border-color,box-shadow] focus-within:border-ring focus-within:ring-1 focus-within:ring-ring",
          problem && "border-danger-solid",
        )}
      >
        <AttachmentTray files={files} testId={testIds.form} />
        <label htmlFor={`${ids}-text`} className="sr-only">
          {texts.label}
        </label>
        <textarea
          id={`${ids}-text`}
          ref={field}
          value={text}
          rows={rows}
          placeholder={texts.placeholder}
          onChange={(event) => {
            setText(event.target.value);
            setProblem(null);
            setSent(false);
          }}
          onPaste={(event) => {
            const pasted = pastedFiles(event);
            if (!pasted.length) return;
            event.preventDefault();
            setSent(false);
            files.add(pasted);
          }}
          onKeyDown={(event) => {
            if (isSendShortcut(event.nativeEvent)) {
              event.preventDefault();
              submit();
            }
          }}
          className={cn(
            "block w-full resize-y border-0 bg-transparent p-3 text-sm leading-5 text-foreground outline-none placeholder:text-fg-subtle focus-visible:outline-none max-sm:text-base",
            rows > 2 ? "max-h-60 min-h-[76px]" : "max-h-48 min-h-[60px]",
          )}
          aria-invalid={problem ? true : undefined}
          aria-describedby={describedBy}
          aria-keyshortcuts="Meta+Enter Control+Enter"
          data-testid={testIds.text}
        />
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t p-2">
          <AttachButton onFiles={files.add} testId={testIds.form} />
          <p id={`${ids}-hint`} className="min-w-0 flex-1 basis-40 text-xs text-pretty text-fg-subtle" data-testid={testIds.hint}>
            {texts.hint}
          </p>
          <span aria-live="polite" className="text-xs font-medium text-success empty:hidden" data-testid={testIds.sent}>
            {sent ? (
              <span className="inline-flex items-center gap-1.5">
                <CircleCheck className="size-3.5 shrink-0" aria-hidden="true" />
                {sentText && answer ? sentText(answer) : texts.sent}
              </span>
            ) : null}
          </span>
          {bytes >= MAX_MESSAGE_BYTES * COUNT_FROM ? (
            <span className={cn("text-xs text-muted-foreground tabular-nums", long && "font-medium text-danger")}>{texts.bytes(bytes)}</span>
          ) : null}
          <Button type="submit" size="sm" className="ml-auto shrink-0" busy={send.isPending} aria-keyshortcuts="Meta+Enter Control+Enter" data-testid={testIds.send}>
            <ArrowUp aria-hidden="true" />
            {send.isPending ? texts.sending : texts.send}
            {modifier && !send.isPending ? (
              <Kbd className="ml-0.5 border-current bg-transparent text-current opacity-70" aria-hidden="true">
                {shortcutText("send", modifier)}
              </Kbd>
            ) : null}
          </Button>
        </div>
      </div>
      {problem ? (
        <p id={`${ids}-problem`} className="text-xs font-medium text-danger" data-testid={testIds.problem}>
          {problem === "blank" ? texts.blank : problem === "long" ? texts.long : tFiles("notReady")}
        </p>
      ) : null}
      {error ? <InlineError text={error.text} detail={error.detail} requestId={error.requestId} /> : null}
    </form>
  );
}
