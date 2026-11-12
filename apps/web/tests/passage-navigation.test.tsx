import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SourceLibrary } from "../src/components/source-library";

const { router } = vi.hoisted(() => ({ router: { replace: vi.fn() } }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("../src/components/research-runs", () => ({ ResearchRuns: () => null }));
vi.mock("../src/components/research-assistant", () => ({
  ResearchAssistant: ({ onCitation, onExpired }: {
    onCitation: (item: { source_id: string; ordinal: number }, trigger: HTMLButtonElement) => void;
    onExpired: () => void;
  }) => <>
    <button onClick={(e) => onCitation({ source_id: "a", ordinal: 1 }, e.currentTarget)}>
      Citation A
    </button>
    <button onClick={(e) => onCitation({ source_id: "b", ordinal: 4 }, e.currentTarget)}>
      Citation B
    </button>
    <button onClick={onExpired}>Expire session</button>
  </>,
}));

const sources = ["a", "b"].map((id, index) => ({
  id, title: `Schedule ${id.toUpperCase()}`, kind: "pdf", status: "ready",
  page_count: 10, chunk_count: 10, character_count: 500, attempts: 1,
  ordinal: index === 0 ? 2 : 6,
}));
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { "Content-Type": "application/json" },
});
const page = (items: object[]) => ({ items, pending: 0, next_offset: null });

function setup() {
  const requests: { id: string; signal?: AbortSignal | null; resolve: (value: Response) => void }[] = [];
  let deleted: string | undefined;
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => {
    if (options?.method === "DELETE") {
      deleted = url.split("/").at(-1);
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (url.includes("/sources?")) {
      return Promise.resolve(json(page(sources.filter(({ id }) => id !== deleted))));
    }
    if (url.endsWith("/search")) {
      return Promise.resolve(json({
        indexed_sources: 2, incomplete_sources: 0,
        items: sources.map((source) => ({
          ...source, source_id: source.id, chunk_id: source.id, similarity: 0.7,
          text: source.title, page_number: source.ordinal + 1,
        })),
      }));
    }
    if (url.includes("/chunks?")) {
      const ordinal = Number(new URL(url, "http://localhost").searchParams.get("offset"));
      return Promise.resolve(json(page([{ id: url, ordinal, page_number: ordinal + 1, text: url }])));
    }
    return new Promise<Response>((resolve) => {
      requests.push({ id: url.split("/").at(-1)!, signal: options?.signal, resolve });
    });
  }));
  const library = (id = "first") => <SourceLibrary workspaceId={id} workspaceName="Test" owner />;
  return { ...render(library()), requests, library };
}

async function searchButtons() {
  const search = within(screen.getByRole("region", { name: "Search by meaning" }));
  fireEvent.change(search.getByRole("searchbox"), { target: { value: "schedule" } });
  fireEvent.click(search.getByRole("button", { name: "Find passages" }));
  return [
    await search.findByRole("button", { name: "Open excerpt 3 from Schedule A" }),
    search.getByRole("button", { name: "Open excerpt 7 from Schedule B" }),
  ] as const;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  router.replace.mockClear();
});

it.each(["citations", "search", "mixed"])("keeps the latest of two %s requests", async (route) => {
  const { requests } = setup();
  const [searchA, searchB] = await searchButtons();
  const first = route === "search" ? searchA : screen.getByRole("button", { name: "Citation A" });
  const last = route === "citations" ? screen.getByRole("button", { name: "Citation B" }) : searchB;
  fireEvent.click(first);
  fireEvent.click(last);
  await act(async () => requests[1].resolve(json(sources[1])));
  const viewer = screen.getByRole("region", { name: "Schedule B" });
  const pageNumber = route === "citations" ? 5 : 7;
  expect(within(viewer).getByText(new RegExp(`PAGE ${pageNumber}$`))).toBeVisible();
  await act(async () => requests[0].resolve(route === "mixed" ? json({}, 404) : json(sources[0])));
  expect(screen.getByRole("region", { name: "Schedule B" })).toBeVisible();
  expect(screen.queryByRole("region", { name: "Schedule A" })).toBeNull();
  expect(requests[0].signal?.aborted).toBe(true);
  fireEvent.click(within(viewer).getByRole("button", { name: "Close excerpts" }));
  expect(last).toHaveFocus();
});

it.each(["close", "workspace", "unmount", "expired", "delete"])(
  "invalidates a pending lookup on %s", async (action) => {
    const { requests, library, rerender, unmount } = setup();
    await screen.findByRole("heading", { name: "Schedule A" });
    const read = screen.getByRole("button", { name: "Read excerpts from Schedule A" });
    fireEvent.click(read);
    fireEvent.click(screen.getByRole("button", { name: "Citation A" }));
    if (action === "close") {
      fireEvent.click(screen.getByRole("button", { name: "Close excerpts" }));
      expect(read).toHaveFocus();
    } else if (action === "workspace") rerender(library("second"));
    else if (action === "unmount") unmount();
    else if (action === "expired") fireEvent.click(screen.getByRole("button", { name: "Expire session" }));
    else {
      HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
      HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
      fireEvent.click(screen.getByRole("button", { name: "Delete source Schedule A" }));
      fireEvent.click(screen.getByRole("button", { name: "Permanently delete source" }));
      await screen.findByText(/Source deleted\./);
    }
    await act(async () => requests[0].resolve(json(sources[0])));
    expect(screen.queryByRole("region", { name: "Schedule A" })).toBeNull();
    expect(requests[0].signal?.aborted).toBe(true);
  },
);
