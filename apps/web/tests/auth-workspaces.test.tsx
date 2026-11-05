vi.mock("../src/components/source-library", () => ({
  SourceLibrary: () => null,
}));

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AuthForm } from "../src/components/auth-form";
import { AuthenticatedWorkspace } from "../src/components/authenticated-workspace";
import { WorkspaceManager } from "../src/components/workspace-manager";

const { replace, refresh } = vi.hoisted(() => ({
  replace: vi.fn(),
  refresh: vi.fn(),
}));
const router = { replace, refresh };
vi.mock("next/navigation", () => ({ useRouter: () => router }));
const user = { id: "user-1", email: "person@example.com" };
const workspace = {
  id: "workspace-1",
  name: "Research",
  owner_id: user.id,
  role: "owner",
  created_at: "2026-11-02T10:00:00Z",
  updated_at: "2026-11-02T10:00:00Z",
};
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
beforeEach(() => {
  HTMLDialogElement.prototype.close = vi.fn();
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/workspace");
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("submits registration through the same-origin API and redirects", async () => {
  const fetcher = vi.fn().mockResolvedValue(json(user, 201));
  vi.stubGlobal("fetch", fetcher);
  render(<AuthForm mode="register" />);
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: user.email },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "a unique long passphrase" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/workspace"));
  expect(fetcher.mock.calls[0][0]).toBe("/api/atlas/auth/register");
  expect(fetcher.mock.calls[0][1].headers["X-Atlas-CSRF"]).toBe("1");
});

it("validates registration password strength before a request", () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  render(<AuthForm mode="register" />);
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: user.email },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "a".repeat(20) },
  });
  fireEvent.submit(
    screen.getByRole("button", { name: "Create account" }).closest("form")!,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("five distinct");
  expect(fetcher).not.toHaveBeenCalled();
});

it("shows submission state and a safe login error", async () => {
  let resolve!: (response: Response) => void;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      () =>
        new Promise<Response>((done) => {
          resolve = done;
        }),
    ),
  );
  render(<AuthForm mode="login" />);
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: user.email },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "incorrect" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect(screen.getByRole("button", { name: "Please wait…" })).toBeDisabled();
  resolve(json({ error: { message: "Invalid email or password." } }, 401));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Invalid email or password.",
  );
  expect(replace).not.toHaveBeenCalled();
});

it("redirects unauthenticated workspace navigation without rendering private data", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(json({ error: { message: "Log in" } }, 401)),
  );
  render(<AuthenticatedWorkspace />);
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
  expect(screen.queryByText("Your workspaces")).not.toBeInTheDocument();
});

it("allows retry after session-check failure", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  render(<AuthenticatedWorkspace />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Unable to check your session",
  );
  expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
});

it("creates a workspace, selects it, and renames it", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(json([]))
    .mockResolvedValueOnce(json(workspace, 201))
    .mockResolvedValueOnce(json({ ...workspace, name: "Renamed" }));
  vi.stubGlobal("fetch", fetcher);
  render(<WorkspaceManager user={user} />);
  await screen.findByText(/Create your first workspace/);
  fireEvent.change(screen.getByLabelText("Create a workspace"), {
    target: { value: "Research" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create workspace" }));
  await screen.findByText("Workspace created.");
  expect(screen.getByLabelText("Selected workspace")).toHaveValue(workspace.id);
  fireEvent.change(screen.getByLabelText("Workspace name"), {
    target: { value: "Renamed" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Rename" }));
  await screen.findByText("Workspace renamed.");
  expect(fetcher.mock.calls[2][1].method).toBe("PATCH");
});

it("switches selection and keeps member workspaces read-only", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      json([
        workspace,
        {
          ...workspace,
          id: "shared",
          name: "Shared",
          owner_id: "other",
          role: "member",
        },
      ]),
    ),
  );
  render(<WorkspaceManager user={user} />);
  await screen.findByLabelText("Selected workspace");
  fireEvent.change(screen.getByLabelText("Selected workspace"), {
    target: { value: "shared" },
  });
  expect(screen.getByText(/Member · read access/)).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Rename" }),
  ).not.toBeInTheDocument();
});

it("handles expired sessions on mutations", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(json([]))
      .mockResolvedValueOnce(json({ error: { message: "Log in" } }, 401)),
  );
  render(<WorkspaceManager user={user} />);
  await screen.findByText(/Create your first workspace/);
  fireEvent.change(screen.getByLabelText("Create a workspace"), {
    target: { value: "Research" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create workspace" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/login?expired=1"));
});
