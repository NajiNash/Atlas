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
