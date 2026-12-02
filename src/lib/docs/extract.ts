import { inflateRawSync } from "node:zlib";
import { MAX_EXTRACT_BYTES, MAX_TEXT_CHARS, docKind, type TextStatus } from "./kinds";

// The text of a document a person brings: a PDF, a Word file (DOCX), a text or Markdown file. The text is what the
// brief, the space's knowledge and the crew's prompts read; the file itself stays in the bucket.

export type { TextStatus };
export { DOCUMENT_ACCEPT, TEXT_STATUS_LABEL, MAX_EXTRACT_BYTES, MAX_TEXT_CHARS, docKind, isDocument, type DocKind } from "./kinds";

export interface Extracted {
  status: TextStatus;
  /** The text, whitespace tidied and cut at MAX_TEXT_CHARS; "" unless status is ok. */
  text: string;
  /** Whether the text was cut. */
  cut: boolean;
}

const none = (status: TextStatus): Extracted => ({ status, text: "", cut: false });

/** The text of a document's bytes. Never throws: a file it cannot read is `failed`. */
export async function extractText(bytes: Uint8Array, contentType: string, name = ""): Promise<Extracted> {
  const kind = docKind(contentType, name);
  if (!kind) return none("unsupported");
  if (bytes.byteLength > MAX_EXTRACT_BYTES) return none("too_large");
  try {
    let raw: string;
    if (kind === "pdf") raw = await pdfText(bytes);
    else if (kind === "docx") raw = docxText(bytes);
    else raw = new TextDecoder("utf-8").decode(bytes).replace(/^\uFEFF/, "");
    return finish(raw);
  } catch {
    return none("failed");
  }
}

function finish(raw: string): Extracted {
  const text = raw
    .replace(/\r\n?/g, "\n")
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  if (!text) return none("no_text");
  const cut = text.length > MAX_TEXT_CHARS;
  return { status: "ok", text: cut ? text.slice(0, MAX_TEXT_CHARS) : text, cut };
}

async function pdfText(bytes: Uint8Array): Promise<string> {
  const { extractText: pdf, getDocumentProxy } = await import("unpdf");
  // pdf.js takes the buffer over: give it a copy so the caller's bytes stay whole.
  const doc = await getDocumentProxy(new Uint8Array(bytes));
  try {
    const out = await pdf(doc, { mergePages: false });
    return out.text.join("\n\n");
  } finally {
    await (doc as { destroy?: () => Promise<void> }).destroy?.().catch(() => undefined);
  }
}

// DOCX: a zip whose word/document.xml holds the body. Read with the zip's central directory, so no library is needed.

/** The entry `want` of a zip, inflated; null when the zip has no such entry. */
export function unzipEntry(zip: Uint8Array, want: string): Uint8Array | null {
  const buf = Buffer.from(zip.buffer, zip.byteOffset, zip.byteLength);
  // The end of central directory record is in the last 64 KiB plus its 22 bytes.
  let eocd = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65_557); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error("not a zip");
  const count = buf.readUInt16LE(eocd + 10);
  let p = buf.readUInt32LE(eocd + 16);
  for (let n = 0; n < count; n++) {
    if (buf.readUInt32LE(p) !== 0x02014b50) throw new Error("bad zip directory");
    const method = buf.readUInt16LE(p + 10);
    const size = buf.readUInt32LE(p + 20);
    const nameLen = buf.readUInt16LE(p + 28);
    const extraLen = buf.readUInt16LE(p + 30);
    const commentLen = buf.readUInt16LE(p + 32);
    const local = buf.readUInt32LE(p + 42);
    const name = buf.toString("utf8", p + 46, p + 46 + nameLen);
    p += 46 + nameLen + extraLen + commentLen;
    if (name !== want) continue;
    if (buf.readUInt32LE(local) !== 0x04034b50) throw new Error("bad zip entry");
    const start = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
    const data = buf.subarray(start, start + size);
    if (method === 0) return data;
    if (method === 8) return inflateRawSync(data, { maxOutputLength: MAX_EXTRACT_BYTES * 4 });
    throw new Error("unsupported zip compression");
  }
  return null;
}

const ENTITIES: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };

/** The text of a Word document's body: a line per paragraph, tabs and breaks kept. */
export function docxText(bytes: Uint8Array): string {
  const xml = unzipEntry(bytes, "word/document.xml");
  if (!xml) throw new Error("not a Word document");
  return Buffer.from(xml)
    .toString("utf8")
    .replace(/<w:tab\/>/g, "\t")
    .replace(/<w:(br|cr)\/>/g, "\n")
    .replace(/<\/w:p>/g, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e: string) => {
      if (e[0] === "#") {
        const code = e[1] === "x" || e[1] === "X" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
        return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : "";
      }
      return ENTITIES[e.toLowerCase()] ?? m;
    });
}
