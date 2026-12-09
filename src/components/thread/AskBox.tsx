"use client";

import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { SOPS, type SopKey } from "@/lib/create/flow";
import { uploadAsset } from "@/lib/dam/upload-client";
import { DOCUMENT_ACCEPT, MAX_EXTRACT_BYTES, isDocument, type TextStatus } from "@/lib/docs/kinds";
import { api } from "../create/api";
import type { SpaceOption } from "../studio/SpacePage";
import { AgentShape } from "../ui/AgentMark";
import { Button } from "../ui/Button";
import { ToggleChip } from "../ui/Chip";
import { useT } from "../ui/PrefsProvider";
import { sopLabel } from "./labels";

/** The thread's title: the brief's first line, cut at a word under 200 characters. */
export function titleOf(brief: string): string {
  const line = brief.trim().split("\n")[0]!.trim();
  if (line.length <= 200) return line;
  const cut = line.slice(0, 199);
  return `${cut.slice(0, cut.lastIndexOf(" ") > 120 ? cut.lastIndexOf(" ") : 199)}...`.slice(0, 200);
}

/** The most of a brief file's text the Context step keeps beside the notes; the step's payload holds 64k characters. */
const MAX_DOC_CHARS = 50_000;
const MAX_BRIEF = 8000;

interface Attached {
  assetId: string;
  name: string;
  text: string;
}

/**
 * The box that starts a thread: the brief in the person's words, the brand space and the SOP. The brief's first line
 * names the campaign and the whole brief becomes its Context notes; then the desk opens on the new thread. A brief
 * file (PDF, DOCX, TXT, MD) is uploaded to the space's assets, its text read on the server and put in the brief, and
 * the Context step keeps the document beside the notes.
 */
export function AskBox({ spaces, initialText = "" }: { spaces: SpaceOption[]; initialText?: string }) {
  const t = useT();
  const id = useId();
  const router = useRouter();
  const writable = spaces.filter((s) => s.role !== "viewer");
  const [space, setSpace] = useState(writable[0]?.slug ?? "");
  const [sop, setSop] = useState<SopKey>("integrated-campaign");
  const [text, setText] = useState(initialText);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [doc, setDoc] = useState<Attached | null>(null);
  const [docNote, setDocNote] = useState("");

  if (writable.length === 0) return <p className="m-0 text-sm text-ink-2">{t("ask.noSpace")}</p>;

  async function start() {
    const brief = text.trim();
    if (!brief) return;
    setBusy(true);
    setError("");
    try {
      const { id: campaign } = await api<{ id: string }>("/api/campaigns", { method: "POST", body: { space, title: titleOf(brief), sop } });
      const payload: Record<string, unknown> = { notes: brief };
      if (doc) payload.document = { assetId: doc.assetId, name: doc.name, text: doc.text.slice(0, MAX_DOC_CHARS) };
      await api(`/api/campaigns/${campaign}/steps/context`, { method: "PUT", body: { payload } });
      router.push(`/create/${campaign}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  async function attach(file: File) {
    setError("");
    setDoc(null);
    if (!isDocument(file.type, file.name)) return setDocNote(t("ask.unreadable", { name: file.name }));
    if (file.size > MAX_EXTRACT_BYTES) return setDocNote(t("ask.tooLarge", { name: file.name }));
    setBusy(true);
    setDocNote(t("ask.reading", { name: file.name }));
    try {
      const assetId = await uploadAsset(space, file);
      const out = await api<{ status: TextStatus; text: string }>(`/api/dam/assets/${assetId}/text`);
      if (out.status === "ok") {
        setDoc({ assetId, name: file.name, text: out.text });
        setText((cur) => (cur.trim() ? cur : `${file.name.replace(/\.[^.]+$/, "")}\n\n${out.text}`.slice(0, MAX_BRIEF)));
        setDocNote(t("ask.read", { name: file.name }));
      } else if (out.status === "no_text") setDocNote(t("ask.noText", { name: file.name }));
      else if (out.status === "too_large") setDocNote(t("ask.tooLarge", { name: file.name }));
      else setDocNote(t("ask.unreadable", { name: file.name }));
    } catch (e) {
      setDocNote("");
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      aria-labelledby={`${id}-title`}
      onSubmit={(e) => {
        e.preventDefault();
        void start();
      }}
      className="flex flex-col gap-3 rounded-2xl border border-line-2 bg-panel p-4"
    >
      <h2 id={`${id}-title`} className="m-0 text-[15px] font-semibold">
        {t("ask.title")}
      </h2>
      <label htmlFor={`${id}-brief`} className="sr-only">
        {t("ask.brief")}
      </label>
      <textarea
        id={`${id}-brief`}
        rows={3}
        value={text}
        maxLength={MAX_BRIEF}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            void start();
          }
        }}
        placeholder={t("ask.placeholder")}
        className="w-full resize-y rounded-lg border border-line bg-field p-3 text-sm leading-relaxed"
      />
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
        <label htmlFor={`${id}-file`} className="inline-flex min-h-11 cursor-pointer items-center rounded-lg border border-line px-3 text-sm text-ink sm:min-h-9">
          {t("ask.attach")}
        </label>
        <input
          id={`${id}-file`}
          type="file"
          accept={DOCUMENT_ACCEPT}
          disabled={busy}
          className="sr-only"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void attach(file);
          }}
        />
        <span className="text-ink-3">{t("ask.attachHint")}</span>
        {docNote && (
          <span role="status" className="basis-full">
            {docNote}
          </span>
        )}
      </div>
      <fieldset className="m-0 flex flex-wrap gap-1.5 border-0 p-0">
        <legend className="mb-1.5 text-xs text-ink-2">{t("ask.sop")}</legend>
        {SOPS.map((s) => (
          <ToggleChip key={s.key} pressed={sop === s.key} onClick={() => setSop(s.key)} className="min-h-11 sm:min-h-0">
            {sopLabel(t, s.key)}
          </ToggleChip>
        ))}
      </fieldset>
      <div className="flex flex-wrap items-end gap-2">
        {writable.length > 1 && (
          <label className="flex flex-col gap-1 text-xs text-ink-2">
            {t("ask.space")}
            <select value={space} onChange={(e) => setSpace(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-2 text-sm text-ink sm:h-9">
              {writable.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <span className="inline-flex min-h-9 flex-1 items-center gap-1.5 text-xs text-ink-3">
          <AgentShape agent="compliance" size={13} />
          {t("composer.compliance")}
        </span>
        <Button type="submit" variant="primary" disabled={busy || !text.trim()} className="h-11 sm:h-9">
          {busy ? t("ask.starting") : t("ask.start")}
        </Button>
      </div>
      {error && (
        <p role="alert" className="m-0 text-[13px] text-bad">
          {error}
        </p>
      )}
    </form>
  );
}
