import { deflateRawSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CampaignFacts, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { crewOf } from "@/lib/crew/profiles";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import { DOCUMENT_ACCEPT, MAX_EXTRACT_BYTES, MAX_TEXT_CHARS, TEXT_STATUS_LABEL, docKind, extractText, isDocument, unzipEntry } from "@/lib/docs/extract";
import { knowledgeForPrompt, type PromptItem } from "@/lib/knowledge/lifecycle";

// A document a person brings (PDF, DOCX, TXT, MD) has its text read, with a size cap; a scan with no text layer says
// so; and the text the space approved reaches the crew's prompt through the DLP inspection.

const enc = new TextEncoder();

/** A one-page PDF; `text` drawn with a standard font when given, an empty page (as a scan without OCR reads) when not. */
function pdf(text: string | null): Uint8Array {
  const stream = text === null ? "" : `BT /F1 18 Tf 72 720 Td (${text.replace(/[()\\]/g, (c) => `\\${c}`)}) Tj ET`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R${text === null ? "" : " /Resources << /Font << /F1 5 0 R >> >>"} >>`,
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((o, i) => {
    offsets.push(out.length);
    out += `${i + 1} 0 obj\n${o}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("")}`;
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return enc.encode(out);
}

/** A zip of `files`, each deflated, with its central directory: what a DOCX is. */
function zip(files: Record<string, string>): Uint8Array {
  const locals: Buffer[] = [];
  const central: Buffer[] = [];
  let offset = 0;
  for (const [name, body] of Object.entries(files)) {
    const raw = Buffer.from(body, "utf8");
    const data = deflateRawSync(raw);
    const n = Buffer.from(name, "utf8");
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(n.length, 26);
    locals.push(local, n, data);
    const dir = Buffer.alloc(46);
    dir.writeUInt32LE(0x02014b50, 0);
    dir.writeUInt16LE(20, 4);
    dir.writeUInt16LE(20, 6);
    dir.writeUInt16LE(8, 10);
    dir.writeUInt32LE(data.length, 20);
    dir.writeUInt32LE(raw.length, 24);
    dir.writeUInt16LE(n.length, 28);
    dir.writeUInt32LE(offset, 42);
    central.push(dir, n);
    offset += 30 + n.length + data.length;
  }
  const cd = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(Object.keys(files).length, 8);
  end.writeUInt16LE(Object.keys(files).length, 10);
  end.writeUInt32LE(cd.length, 12);
  end.writeUInt32LE(offset, 16);
  return new Uint8Array(Buffer.concat([...locals, cd, end]));
}

const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const docx = (paragraphs: string[]) =>
  zip({
    "[Content_Types].xml": "<Types/>",
    "word/document.xml": `<?xml version="1.0"?><w:document xmlns:w="w"><w:body>${paragraphs.map((p) => `<w:p><w:r><w:t>${p}</w:t></w:r></w:p>`).join("")}</w:body></w:document>`,
  });

describe("document text", () => {
  it("knows a document by its type or its name", () => {
    expect(docKind("application/pdf")).toBe("pdf");
    expect(docKind("application/octet-stream", "Brief.DOCX")).toBe("docx");
    expect(docKind("text/plain; charset=utf-8")).toBe("txt");
    expect(docKind("", "notes.md")).toBe("md");
    expect(docKind("image/png", "kv.png")).toBeNull();
    expect(isDocument("video/mp4", "clip.mp4")).toBe(false);
    expect(DOCUMENT_ACCEPT).toContain(".pdf");
    expect(DOCUMENT_ACCEPT).toContain(DOCX);
  });

  it("reads the text layer of a PDF", async () => {
    const out = await extractText(pdf("Spring launch brief: audience Gen Z"), "application/pdf", "brief.pdf");
    expect(out.status).toBe("ok");
    expect(out.text).toContain("Spring launch brief: audience Gen Z");
  });

  it("marks a scanned PDF with no text layer as having no text", async () => {
    const out = await extractText(pdf(null), "application/pdf", "scan.pdf");
    expect(out).toEqual({ status: "no_text", text: "", cut: false });
    expect(TEXT_STATUS_LABEL.no_text).toBe("không có text");
  });

  it("reads the paragraphs of a Word document, entities decoded", async () => {
    const bytes = docx(["Goal: awareness", "Tone: warm &amp; direct", "Deadline &#8211; May"]);
    expect(unzipEntry(bytes, "word/missing.xml")).toBeNull();
    const out = await extractText(bytes, DOCX, "brief.docx");
    expect(out.status).toBe("ok");
    expect(out.text.split("\n")).toEqual(["Goal: awareness", "Tone: warm & direct", "Deadline – May"]);
  });

  it("reads TXT and Markdown, and refuses what is not a document", async () => {
    expect(await extractText(enc.encode("﻿Line one\r\nLine two\n\n\n\nEnd"), "text/plain", "a.txt")).toEqual({ status: "ok", text: "Line one\nLine two\n\nEnd", cut: false });
    expect((await extractText(enc.encode("# Brief\n- Gen Z"), "text/markdown", "a.md")).text).toBe("# Brief\n- Gen Z");
    expect((await extractText(enc.encode("   \n "), "text/plain", "empty.txt")).status).toBe("no_text");
    expect((await extractText(enc.encode("x"), "image/png", "kv.png")).status).toBe("unsupported");
    expect((await extractText(enc.encode("not a zip"), DOCX, "broken.docx")).status).toBe("failed");
  });

  it("caps the size of a file it reads and of the text it keeps", async () => {
    expect((await extractText(new Uint8Array(MAX_EXTRACT_BYTES + 1), "text/plain", "big.txt")).status).toBe("too_large");
    const long = await extractText(enc.encode("a".repeat(MAX_TEXT_CHARS + 10)), "text/plain", "long.txt");
    expect(long).toMatchObject({ status: "ok", cut: true });
    expect(long.text.length).toBe(MAX_TEXT_CHARS);
  });

  it("pins every new library to an exact version", () => {
    const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")) as { dependencies: Record<string, string> };
    expect(pkg.dependencies.unpdf).toMatch(/^\d+\.\d+\.\d+$/);
  });
});

// The crew's prompt, against a thread in memory and a hub that is a fake.

function memStore(state: CrewState, internal: CrewInternal): ThreadStore<CrewState, CrewInternal> {
  let rec: ThreadRecord<CrewState, CrewInternal> = { id: "thread-1", seq: 0, state, internal };
  return {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
      const cur = structuredClone(rec);
      const change = fn(cur);
      const events = eventsOf(rec.state, change.state, change.events);
      rec = { id: rec.id, seq: rec.seq + events.length, state: change.state ?? rec.state, internal: change.internal ?? rec.internal };
      return change.result;
    },
  };
}

function fakeHub() {
  const calls: { method: string; path: string; body: Record<string, unknown> }[] = [];
  const call = async (path: string, init: RequestInit): Promise<Response> => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" && init.body ? (JSON.parse(init.body) as Record<string, unknown>) : {};
    calls.push({ method, path, body });
    if (method === "POST" && path.endsWith("/dlp/inspect")) {
      const text = body.text as string;
      return Response.json({ mode: "redact", blocked: false, text: text.replace(/4111 1111 1111 1111/g, "[card]"), findings: [] });
    }
    if (method === "POST" && path.endsWith("/task-runs")) return Response.json({ task_id: 801, run_id: 1, attempt: 1, state: "queued", output: null });
    return Response.json({ error: "no route" }, { status: 404 });
  };
  return { calls, call };
}

const item = (over: Partial<PromptItem>): PromptItem => ({ kind: "doc", id: "d", title: "Doc", text: "", status: "approved", validFrom: null, validUntil: null, ...over });

describe("knowledge in the crew's prompt", () => {
  it("carries the approved documents behind the DLP inspection, and never a draft", async () => {
    const hub = fakeHub();
    const knowledge = knowledgeForPrompt([
      item({ id: "a", title: "Tone guide.docx", text: "Speak warmly. Card 4111 1111 1111 1111 on file." }),
      item({ id: "b", title: "Draft claims.pdf", text: "DRAFT-ONLY claim", status: "draft" }),
    ]);
    expect(knowledge.excluded).toEqual([{ kind: "doc", id: "b", title: "Draft claims.pdf", why: "draft" }]);
    const crew = crewOf({ slug: "lumen", name: "Lumen" });
    const facts: CampaignFacts = {
      angleTotal: async () => 31,
      brief: async () => "Context: spring launch.",
      brain: async () => ({ banned: [], standards: [] }),
      gates: async () => [],
      knowledge: async () => knowledge,
    };
    const runtime = new CrewRuntime({
      store: memStore(initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew), initialCrewInternal()),
      hub: hub.call,
      project: "lumen-studio",
      crew,
      facts,
      now: () => 1_700_000_000_000,
      newRunId: () => "run-1",
    });
    await runtime.start();
    const inspect = hub.calls.findIndex((c) => c.path.endsWith("/dlp/inspect"));
    const post = hub.calls.findIndex((c) => c.path.endsWith("/task-runs"));
    expect(inspect).toBeGreaterThanOrEqual(0);
    expect(inspect).toBeLessThan(post);
    expect(hub.calls[inspect]!.body.text).toContain("## Brand knowledge (approved)");
    expect(hub.calls[inspect]!.body.text).toContain("### Tone guide.docx");
    const task = hub.calls[post]!.body.task as string;
    expect(task).toContain("Speak warmly.");
    expect(task).toContain("[card]");
    expect(task).not.toContain("4111");
    expect(task).not.toContain("DRAFT-ONLY");
  });
});
