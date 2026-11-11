import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SemanticSearch } from "../src/components/semantic-search";

const item = { chunk_id: "chunk-a", source_id: "source-a", title: "HTTP guide",
  kind: "pdf", text: "ETag identifies the selected representation.", ordinal: 3,
  page_number: 8, url: null, similarity: 0.2 };
const result = { items: [item], indexed_sources: 1, incomplete_sources: 0 };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json" },
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function submit(query: string) {
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: query } });
  fireEvent.click(screen.getByRole("button", { name: "Find passages" }));
}

it("clears stale results on editing and opens the exact returned source passage", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(result)));
  const inspect = vi.fn();
  render(<SemanticSearch workspaceId="one" onExpired={vi.fn()} onInspect={inspect} />);
  submit("ETag");
  const open = await screen.findByRole("button", { name: "Open excerpt 4 from HTTP guide" });
  fireEvent.click(open);
  expect(inspect).toHaveBeenCalledWith(item, open);
  expect(screen.queryByText(/Similarity|Cosine/)).toBeNull();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "another question" } });
  expect(screen.queryByRole("list", { name: "Ranked passages" })).toBeNull();
});

it("cancels an old query and ignores its late response after a newer result", async () => {
  let resolveOld!: (response: Response) => void;
  const fetcher = vi.fn().mockImplementationOnce(() => new Promise<Response>((resolve) => {
    resolveOld = resolve;
  })).mockResolvedValueOnce(json(result));
  vi.stubGlobal("fetch", fetcher);
  render(<SemanticSearch workspaceId="one" onExpired={vi.fn()} />);
  submit("old query");
  const signal = fetcher.mock.calls[0][1].signal as AbortSignal;
  submit("ETag");
  expect(signal.aborted).toBe(true);
  expect(await screen.findByText(item.text)).toBeVisible();
  await act(async () => resolveOld(json({ ...result, items: [{ ...item, text: "Stale private text" }] })));
  expect(screen.queryByText("Stale private text")).toBeNull();
  expect(screen.getByText(item.text)).toBeVisible();
});

it("distinguishes no relevant matches from an empty library and recovers after failure", async () => {
  vi.stubGlobal("fetch", vi.fn()
    .mockResolvedValueOnce(json({ error: { message: "Search temporarily unavailable" } }, 503))
    .mockResolvedValueOnce(json({ items: [], indexed_sources: 2, incomplete_sources: 0 }))
    .mockResolvedValueOnce(json(result)));
  render(<SemanticSearch workspaceId="one" onExpired={vi.fn()} />);
  submit("a question");
  expect(await screen.findByRole("alert")).toHaveTextContent("Search temporarily unavailable");
  submit("an unrelated question");
  expect(await screen.findByText(/No matching passages/)).toBeVisible();
  submit("ETag");
  expect(await screen.findByText(item.text)).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});
