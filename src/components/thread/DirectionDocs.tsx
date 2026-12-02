"use client";

import { useId, useState } from "react";
import { BP, headOf } from "@/lib/create/proofing";
import { BRIEF_FORMATS, KEY_MESSAGE_DOC, briefDoc, channelsMissing, designBriefMarkdown, keyMessageMarkdown, parseKeyMessage } from "@/lib/create/direction";
import type { FormatKey } from "@/lib/create/flow";
import { api } from "../create/api";
import type { PinRow, VersionRow } from "../create/types";
import { PaperLabel } from "../ui/ArtifactFrame";
import { Button } from "../ui/Button";
import { Markdown } from "../ui/Markdown";
import { useT } from "../ui/PrefsProvider";
import { formatLabel } from "./labels";

// The Translate step's documents: the key message and, for each visual format of the SOP, its design brief. Each is
// a document with numbered versions (as a deliverable has) and review pins; a pin names the section it comments on.

interface Props {
  campaign: string;
  formats: readonly FormatKey[];
  versions: VersionRow[];
  pins: PinRow[];
  /** The channels of the campaign's IMC plan, when it has one. */
  channels: string[];
  canEdit: boolean;
  open: boolean;
  onChange: () => void;
}

export function DirectionDocs(p: Props) {
  const t = useT();
  const docs = [
    { id: KEY_MESSAGE_DOC, title: t("dir.keyMessage"), doc: "key-message" as const, format: undefined },
    ...p.formats.filter((f) => BRIEF_FORMATS.includes(f)).map((f) => ({ id: briefDoc(f), title: t("dir.brief", { format: formatLabel(t, f) }), doc: "brief" as const, format: f })),
  ];
  return (
    <section aria-label={t("dir.title")} className="flex flex-col gap-4">
      <h3 className="m-0 text-[15px] font-semibold">{t("dir.title")}</h3>
      {!p.open && <p className="m-0 rounded-xl border border-warn bg-warn-soft p-3.5 text-[13px] text-ink">{t("dir.locked")}</p>}
      {p.channels.length > 0 && <p className="m-0 text-xs text-ink-3">{t("dir.imcChannels")}</p>}
      {docs.map((d) => (
        <DocCard key={d.id} {...p} {...d} />
      ))}
    </section>
  );
}

function sectionsOf(body: string): string[] {
  return [...body.matchAll(/^##\s+(.+?)\s*$/gm)].map((m) => m[1]!);
}

function DocCard({ campaign, versions, pins, channels, canEdit, open, onChange, id, title, doc, format }: Props & { id: string; title: string; doc: "key-message" | "brief"; format: FormatKey | undefined }) {
  const t = useT();
  const uid = useId();
  const mine = versions.filter((v) => v.format === (id as string));
  const head = headOf(mine);
  const km = doc === "key-message" ? parseKeyMessage(head?.body) : null;
  const missing = km ? channelsMissing(km, channels) : [];
  const template =
    head?.body ??
    (doc === "key-message"
      ? keyMessageMarkdown({ main: "", audiences: [], channels: channels.map((c) => ({ channel: c, message: "" })) })
      : designBriefMarkdown({ format: format!, goal: "", keyMessage: "", mandatory: [], layout: "", colors: "", typography: "", dos: [], donts: [], legal: "" }));
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(template);
  const [section, setSection] = useState(0);
  const [pinBody, setPinBody] = useState("");
  const [error, setError] = useState("");
  const headPins = pins.filter((x) => x.versionId === head?.id);
  const sections = sectionsOf(head?.body ?? "");

  async function act(fn: () => Promise<unknown>) {
    setError("");
    try {
      await fn();
      onChange();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const save = () =>
    act(async () => {
      await api(`/api/campaigns/${campaign}/direction`, { method: "POST", body: { doc, ...(format ? { format } : {}), body: draft } });
      setEditing(false);
    });
  const undo = () => act(() => api(`/api/campaigns/${campaign}/versions/undo`, { method: "POST", body: { format: id } }));
  const pin = () =>
    act(async () => {
      if (!head) return;
      // The pin sits on the section it names: its row of ten along the document's height.
      const y = Math.min(BP, Math.round((section / Math.max(1, sections.length)) * BP));
      await api(`/api/versions/${head.id}/pins`, { method: "POST", body: { kind: "frame", x: 0, y, body: `[${sections[section] ?? ""}] ${pinBody}` } });
      setPinBody("");
    });

  return (
    <article aria-label={title} className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <PaperLabel>{title}</PaperLabel>
        {head && <span className="rounded-md border border-line-2 px-[7px] py-[3px] font-mono text-[11px] text-ink-2">v{head.version}</span>}
        <span className="flex-1" />
        {canEdit && open && !editing && (
          <Button size="sm" onClick={() => (setDraft(template), setEditing(true))}>
            {t("dir.edit")}
          </Button>
        )}
        {canEdit && open && mine.filter((v) => !v.reverted).length > 1 && (
          <Button size="sm" onClick={() => void undo()}>
            {t("dir.undo")}
          </Button>
        )}
      </div>
      {editing ? (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <textarea aria-label={title} rows={16} value={draft} maxLength={20000} onChange={(e) => setDraft(e.target.value)} className="rounded-lg border border-line bg-field p-2.5 font-mono text-[13px]" />
          <div className="flex gap-2">
            <Button type="submit" variant="primary" disabled={!draft.trim()}>
              {t("dir.save")}
            </Button>
            <Button onClick={() => setEditing(false)}>{t("action.cancel")}</Button>
          </div>
        </form>
      ) : head?.body ? (
        <div className="flex flex-col gap-2 rounded-xl border border-paper-line bg-paper px-6 py-5 text-paper-ink shadow-[0_10px_30px_rgba(0,0,0,.18)]">
          <Markdown text={head.body} paper />
        </div>
      ) : (
        <p className="m-0 text-sm text-ink-3">{t("dir.none")}</p>
      )}
      {missing.length > 0 && (
        <p role="status" className="m-0 rounded-xl border border-warn bg-warn-soft p-3 text-[13px] text-ink">
          {t("dir.channelsMissing", { names: missing.join(", ") })}
        </p>
      )}
      {head && canEdit && open && sections.length > 0 && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void pin();
          }}
        >
          <label className="flex flex-col gap-1 text-xs text-ink-2" htmlFor={`${uid}-section`}>
            {t("dir.pinSection")}
            <select id={`${uid}-section`} value={section} onChange={(e) => setSection(Number(e.target.value))} className="h-11 rounded-lg border border-line bg-field px-2 text-sm text-ink sm:h-9">
              {sections.map((s, i) => (
                <option key={s} value={i}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label className="flex min-w-[180px] flex-1 flex-col gap-1 text-xs text-ink-2">
            {t("dir.pinComment")}
            <input value={pinBody} maxLength={1900} onChange={(e) => setPinBody(e.target.value)} className="h-11 rounded-lg border border-line bg-field px-2.5 text-sm text-ink sm:h-9" />
          </label>
          <Button type="submit" variant="primary" disabled={!pinBody.trim()} className="h-11 sm:h-9">
            {t("dir.pin")}
          </Button>
        </form>
      )}
      {headPins.length > 0 && (
        <ol aria-label={t("dir.pins")} className="m-0 flex list-none flex-col gap-1 p-0 text-[13px]">
          {headPins.map((x) => (
            <li key={x.id}>
              <strong className="font-semibold">{x.author}:</strong> {x.body}
            </li>
          ))}
        </ol>
      )}
      {mine.length > 0 && (
        <ol aria-label={t("dir.versions")} className="m-0 flex list-none flex-wrap gap-1.5 p-0">
          {[...mine].reverse().map((v) => (
            <li key={v.id} className={`rounded-md border px-2 py-1 font-mono text-[11px] ${v.id === head?.id ? "border-signal text-signal-ink" : "border-line text-ink-3"} ${v.reverted ? "line-through" : ""}`}>
              v{v.version}
            </li>
          ))}
        </ol>
      )}
      {error && (
        <p role="alert" className="m-0 text-[13px] text-bad">
          {error}
        </p>
      )}
    </article>
  );
}
