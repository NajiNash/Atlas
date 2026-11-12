import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ResearchRuns } from "../src/components/research-runs";

const mock = vi.hoisted(() => ({
  replace: vi.fn(),
  api: vi.fn(),
  runId: "active",
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mock.replace }),
  useSearchParams: () => new URLSearchParams({ workspace: "demo", run: mock.runId }),
}));
vi.mock("../src/components/atlas-api", async (load) => ({
  ...await load<typeof import("../src/components/atlas-api")>(),
  atlasApi: mock.api,
}));

const detail = {
  id: "active", question: "Compare the gate hours.", status: "retrieving", outcome: null,
  plan: ["When does the gate close?"], stages: [], steps: [], report: null, citations: [],
};
const props = { workspaceId: "demo", sources: [], onExpired: vi.fn(), onCitation: vi.fn() };

describe("Research Runs", () => {
  beforeEach(() => {
    mock.api.mockReset();
    mock.runId = "active";
  });

  it("renders active work and restores the server's cancelled state", async () => {
    let cancelled = false;
    mock.api.mockImplementation(async (path: string, method: string) => {
      if (path.includes("/sources?")) return { items: [], next_offset: null };
      if (method === "POST" && path.endsWith("/cancel")) {
        cancelled = true;
        return { ...detail, status: "cancelled" };
      }
      const run = cancelled ? { ...detail, status: "cancelled" } : detail;
      return path.endsWith("/active") ? run : [run];
    });
    render(<ResearchRuns {...props} />);
    const cancel = await screen.findByRole("button", { name: "Cancel run" });
    expect(screen.getByText("When does the gate close?")).toBeVisible();
    fireEvent.click(cancel);
    const article = screen.getByRole("article", { name: "Research run detail" });
    expect(await within(article).findByText("Cancelled", { exact: true })).toBeVisible();
    expect(within(article).queryByRole("button", { name: "Cancel run" })).toBeNull();
    expect(mock.api).toHaveBeenCalledWith(
      "/workspaces/demo/research-runs/active/cancel", "POST", {}, expect.any(AbortSignal),
    );
  });

  it("shows a terminal evidence error without showing a stale report", async () => {
    mock.api.mockImplementation(async (path: string) => {
      if (path.includes("/sources?")) return { items: [], next_offset: null };
      const run = { ...detail, status: "failed", outcome: "evidence_removed" };
      return path.endsWith("/active") ? run : [run];
    });
    render(<ResearchRuns {...props} />);
    expect(await screen.findByText(/A source excerpt changed or was removed/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Cancel run" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Answer" })).toBeNull();
  });

  it("recovers an active run after a temporary status request failure", async () => {
    vi.useFakeTimers();
    try {
      let reads = 0;
      mock.api.mockImplementation(async (path: string) => {
        if (path.includes("/sources?")) return { items: [], next_offset: null };
        if (!path.endsWith("/active")) return [detail];
        reads++;
        if (reads === 2) throw new TypeError("Network unavailable");
        return reads === 1 ? detail : { ...detail, status: "completed" };
      });
      await act(async () => { render(<ResearchRuns {...props} />); });
      const article = screen.getByRole("article", { name: "Research run detail" });
      expect(within(article).getByRole("status")).toHaveTextContent("Searching sources");
      await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
      expect(within(article).getByRole("status")).toHaveTextContent("Searching sources");
      expect(screen.getByRole("alert")).toHaveTextContent("Retrying");
      await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
      expect(within(article).getByRole("status")).toHaveTextContent("Completed");
      expect(screen.queryByRole("alert")).toBeNull();
      expect(reads).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });
});
