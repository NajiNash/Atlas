import { expect, it } from "vitest";
import { readChatStream, type ChatEvent } from "../src/components/chat-stream";

function response(events: object[], split = false, crlf = false) {
  const bytes = new TextEncoder().encode(events.map((event) =>
    `data: ${JSON.stringify(event)}${crlf ? "\r\n\r\n" : "\n\n"}`).join(""));
  return new Response(new ReadableStream({
    start(controller) {
      if (split) for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
      else controller.enqueue(bytes);
      controller.close();
    },
  }));
}

it("reconstructs ordered events across UTF-8 and SSE boundaries", async () => {
  const events = [
    { version: 1, sequence: 1, type: "metadata", conversation_id: "c1" },
    { version: 1, sequence: 2, type: "delta", text: "Résumé [S1]." },
    { version: 1, sequence: 3, type: "citations", citations: [] },
    { version: 1, sequence: 4, type: "done", text: "Résumé [S1]." },
  ];
  const received: ChatEvent[] = [];
  await readChatStream(response(events, true), (event) => received.push(event));
  expect(received).toEqual(events);
  const crlf: ChatEvent[] = [];
  await readChatStream(response(events, true, true), (event) => crlf.push(event));
  expect(crlf).toEqual(events);
});

it("rejects incomplete streams and invalid event order", async () => {
  const metadata = { version: 1, sequence: 1, type: "metadata" };
  await expect(readChatStream(response([metadata]), () => {})).rejects.toThrow("interrupted");
  await expect(readChatStream(response([
    metadata, { version: 1, sequence: 3, type: "delta", text: "Skipped" },
  ]), () => {})).rejects.toThrow("invalid answer stream");
  await expect(readChatStream(response([
    metadata, { version: 1, sequence: 2, type: "done", text: "No citation event" },
  ]), () => {})).rejects.toThrow("invalid answer stream");
});
