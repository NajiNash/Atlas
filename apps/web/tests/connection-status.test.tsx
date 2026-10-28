import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ConnectionStatus } from "../src/components/connection-status";
afterEach(() => vi.unstubAllGlobals());
it("shows connected only when the API confirms database readiness", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue({
        ok: true,
        json: async () => ({ status: "ready", database: "connected" }),
      }),
  );
  render(<ConnectionStatus />);
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent(
      "All systems connected",
    ),
  );
});
it("reports failure honestly and allows a successful retry", async () => {
  const fetcher = vi
    .fn()
    .mockRejectedValueOnce(new Error("Offline"))
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ status: "ready", database: "connected" }),
    });
  vi.stubGlobal("fetch", fetcher);
  render(<ConnectionStatus />);
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("Backend unavailable"),
  );
  fireEvent.click(screen.getByRole("button", { name: "Check connection" }));
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent(
      "All systems connected",
    ),
  );
  expect(fetcher).toHaveBeenCalledTimes(2);
});
it("rejects a successful HTTP response that is not a readiness contract", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue({ ok: true, json: async () => ({ status: "ok" }) }),
  );
  render(<ConnectionStatus />);
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("Backend unavailable"),
  );
});
