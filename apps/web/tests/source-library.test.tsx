import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
  act,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SourceLibrary } from "../src/components/source-library";

const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));
const router = { replace };
vi.mock("../src/components/research-runs", () => ({ ResearchRuns: () => null }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(),
}));

function stubSourceFetch(fetcher: (url: string, options: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", (url: string, options?: RequestInit) => {
    if (url.endsWith("/conversations")) return Promise.resolve(json([]));
    if (url.endsWith("/chat/config")) {
      return Promise.resolve(json({ provider: "ollama", model: "fixture", available: false }));
    }
    return fetcher(url, options ?? {});
  });
}

const pdf = {
  id: "source-1",
  kind: "pdf",
  title: "Field log.pdf",
  status: "ready",
  original_filename: "Field log.pdf",
  original_url: null,
  final_url: null,
  page_count: 1,
  chunk_count: 1,
  character_count: 25,
  attempts: 1,
  error_message: null,
};
const page = (items: object[] = [], pending = 0) => ({
  items,
  pending,
  next_offset: null,
});
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
function library(id = "workspace-1", owner = true) {
  return (
    <SourceLibrary
      key={id}
      workspaceId={id}
      workspaceName="Survey"
      owner={owner}
    />
  );
}

it("announces incomplete indexes and renders ranked, escaped search passages", async () => {
  const fetcher = vi.fn((url: string) =>
    Promise.resolve(url.endsWith("/search") ? json({
      items: [{
        chunk_id: "chunk-1", source_id: "source-1", kind: "pdf",
        title: "Coastal log", page_number: 2, ordinal: 1,
        text: "<script>shoreline notes</script>", url: null, similarity: 0.72,
      }],
      indexed_sources: 1, incomplete_sources: 1,
    }) : json(page([pdf]))),
  );
  stubSourceFetch( fetcher);
  const { rerender } = render(library());
  const search = within(screen.getByRole("region", { name: "Search by meaning" }));
  fireEvent.change(search.getByRole("searchbox"), { target: { value: " Where is the coast? " } });
  fireEvent.click(search.getByRole("button", { name: "Find passages" }));
  expect(await search.findByRole("list", { name: "Ranked passages" })).toHaveTextContent(
    "PDF · Page 2 · Excerpt 2",
  );
  expect(search.getByRole("status")).toHaveTextContent("1 source is missing a complete index");
  expect(search.getByText("<script>shoreline notes</script>")).toBeVisible();
  expect(document.querySelector(".semantic-passage script")).toBeNull();
  expect(search.queryByText(/Similarity|Cosine/)).toBeNull();
  expect(search.getByRole("button", { name: "Open excerpt 2 from Coastal log" })).toBeVisible();
  expect(fetcher.mock.calls.find(([path]) => path.endsWith("/search"))).toEqual([
    "/api/atlas/workspaces/workspace-1/search",
    expect.objectContaining({ method: "POST", body: '{"query":"Where is the coast?"}' }),
  ]);
  rerender(library("workspace-2"));
  expect(screen.getByRole("searchbox")).toHaveValue("");
  expect(screen.queryByRole("list", { name: "Ranked passages" })).toBeNull();
});

it("sends an expired search session back to login", async () => {
  stubSourceFetch( vi.fn((url: string) =>
    Promise.resolve(url.endsWith("/search") ? json({}, 401) : json(page())),
  ));
  render(library());
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Shoreline" } });
  fireEvent.click(screen.getByRole("button", { name: "Find passages" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/login?expired=1"));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  replace.mockClear();
});

it("uploads the selected PDF without manually setting a multipart boundary", async () => {
  const fetcher = vi.fn((url: string) =>
    Promise.resolve(url.endsWith("/upload") ? json(pdf, 202) : json(page())),
  );
  stubSourceFetch( fetcher);
  render(library());
  await screen.findByText("No sources in this workspace yet.");
  fireEvent.change(screen.getByLabelText("Text-based PDF"), {
    target: {
      files: [
        new File(["%PDF-1.7 fixture"], "Field log.pdf", {
          type: "application/pdf",
        }),
      ],
    },
  });
  fireEvent.submit(screen.getByLabelText("Text-based PDF").closest("form")!);
  await screen.findByText(/PDF added to the processing queue/);
  const request = fetcher.mock.calls.find(([url]) =>
    url.endsWith("/upload"),
  ) as unknown as [string, RequestInit];
  expect(request[1].body).toBeInstanceOf(FormData);
  expect((request[1].body as FormData).get("file")).toBeInstanceOf(File);
  expect(request[1].headers).toEqual({ "X-Atlas-CSRF": "1" });
});

it("validates URL schemes and submits a public URL as JSON", async () => {
  const fetcher = vi.fn((url: string) =>
    Promise.resolve(url.endsWith("/url") ? json(pdf, 202) : json(page())),
  );
  stubSourceFetch( fetcher);
  render(library());
  await screen.findByText("No sources in this workspace yet.");
  const field = screen.getByLabelText("Public webpage");
  fireEvent.change(field, { target: { value: "ftp://example.org/file" } });
  fireEvent.submit(field.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "public HTTP or HTTPS",
  );
  fireEvent.change(field, { target: { value: "https://example.org/article" } });
  fireEvent.click(screen.getByRole("button", { name: "Add webpage" }));
  expect(await screen.findByText(/Webpage added/)).toBeVisible();
});

it("polls pending sources, stops after readiness, and previews escaped excerpts", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(json(page([{ ...pdf, status: "queued" }], 1)))
    .mockResolvedValueOnce(json(page([pdf])))
    .mockResolvedValueOnce(
      json(
        page([
          {
            id: "c1",
            ordinal: 0,
            page_number: 1,
            text: "<script>fixture</script>",
          },
        ]),
      ),
    );
  stubSourceFetch( fetcher);
  render(library());
  await act(async () => {});
  expect(screen.getByText("Queued")).toBeVisible();
  await act(async () => vi.advanceTimersByTimeAsync(2000));
  expect(screen.getByText("Ready")).toBeVisible();
  await act(async () => vi.advanceTimersByTimeAsync(6000));
  expect(fetcher).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: /Read excerpts/ }));
  await act(async () => {});
  expect(screen.getByText(/EXCERPT 01 \/ PAGE 1/)).toBeVisible();
  expect(screen.getByText("<script>fixture</script>")).toBeVisible();
  expect(document.querySelector(".excerpt-list script")).toBeNull();
});

it("clears an earlier workspace and keeps member actions read-only", async () => {
  const fetcher = vi.fn((url: string) =>
    Promise.resolve(
      url.includes("workspace-1") ? json(page([pdf])) : json(page()),
    ),
  );
  stubSourceFetch( fetcher);
  const { rerender } = render(library());
  await screen.findByRole("heading", { name: pdf.title });
  rerender(library("workspace-2", false));
  await screen.findByText("No sources in this workspace yet.");
  expect(screen.queryByText(pdf.title)).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Upload PDF" }),
  ).not.toBeInTheDocument();
});

it("retries a failed source and requires confirmation before deletion", async () => {
  const failed = {
    ...pdf,
    status: "failed",
    error_message: "No selectable text was found.",
  };
  let removed = false;
  const fetcher = vi.fn((url: string, request: RequestInit) => {
    if (request.method === "DELETE") {
      removed = true;
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    return Promise.resolve(
      url.endsWith("/retry")
        ? json(failed, 202)
        : json(page(removed ? [] : [failed])),
    );
  });
  stubSourceFetch( fetcher);
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
  render(library());
  await screen.findByText(/No selectable text/);
  fireEvent.click(screen.getByRole("button", { name: /Retry Field log/ }));
  await screen.findByText(/Source queued again/);
  fireEvent.click(
    screen.getByRole("button", { name: /Delete source Field log/ }),
  );
  const modal = screen.getByRole("dialog");
  expect(modal).toHaveTextContent("Delete this source?");
  expect(removed).toBe(false);
  fireEvent.click(
    within(modal).getByRole("button", { name: "Permanently delete source" }),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole("heading", { name: pdf.title }),
    ).not.toBeInTheDocument(),
  );
});

it("clears the library when the API rejects an expired session", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(json({ error: { message: "Sign in." } }, 401)),
  );
  render(library());
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/login?expired=1"));
  expect(
    screen.queryByRole("heading", { name: "Source library" }),
  ).not.toBeInTheDocument();
});
