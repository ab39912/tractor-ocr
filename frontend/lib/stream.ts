import type { StreamEvent } from "./types";

/** Read a newline-delimited JSON stream and call onEvent for each complete line. */
export async function readNdjson(body: ReadableStream<Uint8Array>, onEvent: (ev: StreamEvent) => void) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = drainLines(buffer, onEvent);
  }
  buffer += decoder.decode();
  drainLines(buffer + "\n", onEvent);
}

/** Emit every complete line in `buffer`; return the incomplete remainder. */
export function drainLines(buffer: string, onEvent: (ev: StreamEvent) => void): string {
  let nl: number;
  while ((nl = buffer.indexOf("\n")) >= 0) {
    const line = buffer.slice(0, nl).trim();
    buffer = buffer.slice(nl + 1);
    if (!line) continue;
    try {
      onEvent(JSON.parse(line) as StreamEvent);
    } catch {
      // ignore a malformed line rather than killing the whole answer
    }
  }
  return buffer;
}
