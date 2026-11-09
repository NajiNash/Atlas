import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchAssistant } from "../src/components/research-assistant";

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { "Content-Type": "application/json" },
});
const inquiry = { id: "inquiry-1", title: "Cache notes" };
const citation = {
  label: "S1", source_id: "source-1", chunk_id: "chunk-1", title: "Cache notes",
  ordinal: 1, page_number: 2, text: "An ETag validates cached resources.", kind: "pdf", url: null,
};
const onExpired = vi.fn();
const onCitation = vi.fn();
const { navigation } = vi.hoisted(() => ({
  navigation: { replace: vi.fn(), query: new URLSearchParams() },
}));
vi.mock("next/navigation", () => ({
  useRouter: () => navigation,
  useSearchParams: () => navigation.query,
}));
const desk = () => <ResearchAssistant workspaceId="workspace-1" sources={[]}
  onExpired={onExpired} onCitation={onCitation} />;

afterEach(() => {
  cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); navigation.query = new URLSearchParams();
});

it("loads private history and renders source references with safe text", async () => {
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url.endsWith("/chat/config")) return Promise.resolve(json({
      provider: "ollama", model: "fixture", available: true,
    }));
    if (url.endsWith("/conversations")) return Promise.resolve(json([inquiry]));
    return Promise.resolve(json({ conversation: inquiry, turns: [{
      id: "turn-1", question: "What is a validator?", status: "complete", outcome: "grounded",
      answer: "<script>alert(1)</script> Cached resources can be validated [S1].",
      citations: [citation],
    }] }));
  }));
  navigation.query = new URLSearchParams({ inquiry: "inquiry-1" });
  render(desk());
  expect(await screen.findByText(/<script>alert/)).toBeVisible();
  expect(document.querySelector(".research-answer script")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Inspect S1, Cache notes, page 2" }));
  expect(onCitation).toHaveBeenCalledWith(citation, expect.any(HTMLButtonElement));
  fireEvent.click(screen.getByRole("button", { name: "Cache notes" }));
  expect(await screen.findByRole("button", { name: "Inspect S1, Cache notes, page 2" })).toBeVisible();
  expect(screen.getByLabelText("Inquiry title")).toHaveValue("Cache notes");
});

it("redirects an expired session", async () => {
  vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve(
    url.endsWith("/chat/config")
      ? json({ provider: "hosted", model: "configured-model", available: true })
      : json({}, 401),
  )));
  render(desk());
  await waitFor(() => expect(onExpired).toHaveBeenCalled());
});

it("visibly identifies explicitly configured hosted inference", async () => {
  vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve(
    url.endsWith("/chat/config")
      ? json({ provider: "hosted", model: "configured-model", available: true })
      : json([]),
  )));
  render(desk());
  expect(await screen.findByText(/configured-model/)).toBeVisible();
  expect(screen.getByText(/Selected source excerpts and recent conversation context/)).toBeVisible();
});


it.each(["error", "eof", "delayed eof"])("reconciles stale generating history after %s and permits retry", async (end) => {
  navigation.query = new URLSearchParams({ inquiry: inquiry.id });
  let persisted = "generating";
  let attempts = 0;
  let terminal: ReadableStreamDefaultController<Uint8Array>;
  const encoder = new TextEncoder();
  const frame = (event: object) => encoder.encode(`data: ${JSON.stringify(event)}\n\n`);
  const request = vi.fn((url: string, options?: RequestInit) => {
    if (url.endsWith("/chat/config")) return Promise.resolve(json({
      provider: "ollama", model: "fixture", available: true,
    }));
    if (url.endsWith("/chat/stream")) {
      attempts += 1;
      if (attempts === 1) return Promise.resolve(new Response(new ReadableStream({
        start(controller) {
          terminal = controller;
          controller.enqueue(frame({ version: 1, sequence: 1, type: "metadata", turn_id: "t1" }));
        },
      })));
      persisted = "complete";
      return Promise.resolve(new Response(new ReadableStream({ start(controller) {
        for (const event of [
          { version: 1, sequence: 1, type: "metadata", turn_id: "t2" },
          { version: 1, sequence: 2, type: "citations", citations: [citation] },
          { version: 1, sequence: 3, type: "done", text: "A verified answer [S1]." },
        ]) controller.enqueue(frame(event));
        controller.close();
      } })));
    }
    if (url.endsWith("/conversations")) return Promise.resolve(json([inquiry]));
    expect(options?.method || "GET").toBe("GET");
    return Promise.resolve(json({ conversation: inquiry, turns: [{
      id: "t1", question: "An earlier HTML request", status: persisted === "complete" ? "failed" : persisted,
      outcome: "invalid_citations", answer: null, citations: [],
    }, ...(persisted === "complete" ? [{ id: "t2", question: "Retry HTML request", status: "complete",
      outcome: "overview", answer: "A verified answer [S1].", citations: [citation] }] : [])] }));
  });
  vi.stubGlobal("fetch", request);
  render(desk());
  expect(await screen.findByText(/still in progress/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Three HTML insights" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask Atlas" }));
  await waitFor(() => expect(attempts).toBe(1));
  persisted = end === "delayed eof" ? "generating" : "failed";
  // Error frames follow committed failure; disconnect cancellation can settle later.
  if (end === "error") terminal!.enqueue(frame({ version: 1, sequence: 2, type: "error",
    code: "invalid_citations", message: "Atlas could not validate the references." }));
  terminal!.close();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    end === "error" ? "could not validate" : "interrupted",
  );
  if (end === "delayed eof") {
    expect(await screen.findByText(/Checking the saved status/)).toBeVisible();
    expect(screen.queryByText(/still in progress/)).not.toBeInTheDocument();
    persisted = "failed";
  }
  await waitFor(() => expect(screen.getByText(/This answer did not finish/)).toBeVisible(), {
    timeout: 2500, // Includes the one-second authoritative history reconciliation tick.
  });
  expect(screen.queryByText(/still in progress/)).not.toBeInTheDocument();
  expect(screen.getByLabelText("Your question")).toHaveValue("Three HTML insights");
  fireEvent.click(screen.getByRole("button", { name: "Ask Atlas" }));
  expect(await screen.findByText(/A verified answer/)).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Your question")).toHaveValue("");
});
