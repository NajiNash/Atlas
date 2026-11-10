export interface ChatCitation {
  label: string;
  source_id: string;
  chunk_id: string;
  title: string;
  kind: "pdf" | "url";
  text: string;
  ordinal: number;
  page_number: number | null;
  url: string | null;
}

export interface ChatEvent {
  version: 1;
  sequence: number;
  type: "metadata" | "status" | "delta" | "citations" | "done" | "error";
  conversation_id?: string;
  turn_id?: string;
  text?: string;
  message?: string;
  incomplete_sources?: number;
  code?: string;
  citations?: ChatCitation[];
}

export async function readChatStream(
  response: Response,
  onEvent: (event: ChatEvent) => void,
): Promise<void> {
  if (!response.body) throw new Error("Atlas could not open the answer stream.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let sequence = 0;
  let bytes = 0;
  let terminal = false;
  let cited = false;
  try {
    while (!terminal) {
      const { value, done } = await reader.read();
      bytes += value?.byteLength ?? 0;
      if (bytes > 512 * 1024) throw new Error("The answer stream exceeded its size limit.");
      buffer = (buffer + decoder.decode(value, { stream: !done })).replace(/\r\n/g, "\n");
      let boundary: number;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, boundary);
        if (frame.length > 65536) throw new Error("The answer stream exceeded its frame limit.");
        buffer = buffer.slice(boundary + 2);
        const data = frame.split("\n").filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart()).join("\n");
        if (!data) continue;
        let event: ChatEvent;
        try { event = JSON.parse(data); }
        catch { throw new Error("Atlas received an invalid answer stream."); }
        if (
          !event || typeof event !== "object" ||
          event.version !== 1 || event.sequence !== sequence + 1 || sequence >= 4096 ||
          !["metadata", "status", "delta", "citations", "done", "error"].includes(event.type) ||
          (sequence === 0 && event.type !== "metadata") ||
          (sequence > 0 && event.type === "metadata") ||
          (event.type === "delta" && (typeof event.text !== "string" || cited)) ||
          (event.type === "citations" && (cited || !Array.isArray(event.citations))) ||
          (event.type === "done" && (!cited || typeof event.text !== "string"))
        ) throw new Error("Atlas received an invalid answer stream.");
        sequence = event.sequence;
        if (event.type === "citations") cited = true;
        terminal = event.type === "done" || event.type === "error";
        onEvent(event);
        if (terminal) break;
      }
      if (buffer.length > 65536) throw new Error("The answer stream exceeded its frame limit.");
      if (done) break;
    }
    if (!terminal) throw new Error("The answer was interrupted. Retry your question.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
