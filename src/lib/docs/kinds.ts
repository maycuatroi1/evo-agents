// The documents whose text is read, the parts the browser needs too: no Node module is imported here.

/** ok: text found; no_text: a PDF with no text layer (a scan), or an empty file; unsupported: not a document;
 * too_large: past MAX_EXTRACT_BYTES; failed: the file could not be read. */
export type TextStatus = "ok" | "no_text" | "unsupported" | "too_large" | "failed";

/** The largest file whose text is read. */
export const MAX_EXTRACT_BYTES = 20 * 1024 * 1024;
/** The most text kept of one file. */
export const MAX_TEXT_CHARS = 200_000;

export type DocKind = "pdf" | "docx" | "txt" | "md";

const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

/** The kind of document a file is, by its content type and then its name; null when it is not one. */
export function docKind(contentType: string, name = ""): DocKind | null {
  const t = contentType.toLowerCase().split(";")[0]!.trim();
  const ext = name.toLowerCase().split(".").pop() ?? "";
  if (t === "application/pdf" || ext === "pdf") return "pdf";
  if (t === DOCX || ext === "docx") return "docx";
  if (t === "text/markdown" || t === "text/x-markdown" || ext === "md" || ext === "markdown") return "md";
  if (t === "text/plain" || ext === "txt") return "txt";
  return null;
}

/** Whether the text of a file is read: a PDF, DOCX, TXT or MD file. */
export const isDocument = (contentType: string, name = "") => docKind(contentType, name) !== null;

/** The input of a file picker that takes documents. */
export const DOCUMENT_ACCEPT = ".pdf,.docx,.txt,.md,application/pdf,text/plain,text/markdown," + DOCX;

/** The words a person reads for a status. */
export const TEXT_STATUS_LABEL: Record<TextStatus, string> = {
  ok: "text extracted",
  no_text: "không có text",
  unsupported: "not a document",
  too_large: "too large to read",
  failed: "could not be read",
};
