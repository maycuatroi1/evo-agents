// Reads the frames of a Server-Sent Events body as they arrive: the Graph screen's POST /api/graph/ask answers with
// one, which EventSource cannot send (it only GETs). Only `data:` lines are read; a frame ends at a blank line.

export class SseReader {
  private buf = "";

  /** Feed a chunk; the complete frames' data come back, parsed. */
  push(chunk: string): unknown[] {
    this.buf += chunk.replace(/\r\n/g, "\n");
    const out: unknown[] = [];
    let end: number;
    while ((end = this.buf.indexOf("\n\n")) >= 0) {
      const raw = this.buf.slice(0, end);
      this.buf = this.buf.slice(end + 2);
      const data = raw
        .split("\n")
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).replace(/^ /, ""))
        .join("\n");
      if (!data) continue;
      try {
        out.push(JSON.parse(data));
      } catch {
        // not an event of ours
      }
    }
    return out;
  }
}

export async function readSse(body: ReadableStream<Uint8Array>, onEvent: (event: unknown) => void): Promise<void> {
  const reader = body.getReader();
  const dec = new TextDecoder();
  const sse = new SseReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const e of sse.push(dec.decode(value, { stream: true }))) onEvent(e);
  }
  for (const e of sse.push(dec.decode() + "\n\n")) onEvent(e);
}
