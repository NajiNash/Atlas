"use client";
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";
import {
  ApiError,
  atlasApi,
  type CurrentUser,
  type PersonalWorkspace,
} from "./atlas-api";

import { SourceLibrary } from "./source-library";

export function WorkspaceManager({
  user,
  emptyLibrary,
}: {
  user: CurrentUser;
  emptyLibrary?: ReactNode;
}) {
  const router = useRouter();
  const [items, setItems] = useState<PersonalWorkspace[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [name, setName] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const current = items.find((item) => item.id === selected);
  function fail(cause: unknown) {
    if (cause instanceof ApiError && cause.status === 401) {
      setItems([]);
      dialog.current?.close();
      router.replace("/login?expired=1");
    } else
      setError(
        cause instanceof Error
          ? cause.message
          : "Unable to connect. Please try again.",
      );
  }
  useEffect(() => {
    let active = true;
    atlasApi<PersonalWorkspace[]>("/workspaces")
      .then((value) => {
        if (!active) return;
        setItems(value);
        const requested = new URLSearchParams(window.location.search).get(
          "workspace",
        );
        const item =
          value.find((entry) => entry.id === requested) ||
          (!requested ? value[0] : undefined);
        setSelected(item?.id || "");
        setName(item?.name || "");
        if (requested && !item)
          setError("That workspace is unavailable to this account.");
      })
      .catch((cause) => {
        if (!active) return;
        if (cause instanceof ApiError && cause.status === 401)
          router.replace("/login?expired=1");
        else setError("Unable to load workspaces. Please try again.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [router, attempt]);
  function select(item?: PersonalWorkspace) {
    setSelected(item?.id || "");
    setName(item?.name || "");
    setMessage("");
    window.history.replaceState(
      null,
      "",
      item ? `/workspace?workspace=${item.id}` : "/workspace",
    );
  }
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (cause) {
      fail(cause);
    } finally {
      setBusy(false);
    }
  }
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    await run(async () => {
      const item = await atlasApi<PersonalWorkspace>("/workspaces", "POST", {
        name: data.get("workspace_name"),
      });
      setItems((previous) => [...previous, item]);
      select(item);
      form.reset();
      setMessage("Workspace created.");
    });
  }
  return (
    <>
      <section
        className="workspace-manager"
        aria-labelledby="workspaces-title"
        aria-busy={busy || loading}
      >
        <div className="account-row">
          <div>
            <span className="eyebrow">YOUR ATLAS</span>
            <p className="account-email">{user.email}</p>
          </div>
          <button
            className="text-link"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await atlasApi("/auth/logout", "POST", {});
                setItems([]);
                router.replace("/login");
                router.refresh();
              })
            }
          >
            Log out
          </button>
        </div>
        <h2 id="workspaces-title">Your workspaces</h2>
        {loading ? (
          <p role="status">Loading workspaces…</p>
        ) : (
          <>
            {items.length === 0 && (
              <p className="muted">
                An open field. Create your first workspace below.
              </p>
            )}
            {items.length > 0 && (
              <>
                <label htmlFor="workspace-select">Selected workspace</label>
                <select
                  id="workspace-select"
                  value={selected}
                  disabled={busy}
                  onChange={(event) =>
                    select(items.find((item) => item.id === event.target.value))
                  }
                >
                  {!selected && <option value="">Choose a workspace</option>}
                  {items.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} · {item.role}
                    </option>
                  ))}
                </select>
              </>
            )}
            {current && (
              <div className="workspace-details">
                <p className="field-help">
                  {current.role === "owner"
                    ? "Owned by you"
                    : "Member · read access"}{" "}
                  · Created {new Date(current.created_at).toLocaleDateString()}
                </p>
                {current.owner_id === user.id && (
                  <form
                    onSubmit={(event) => {
                      event.preventDefault();
                      run(async () => {
                        const updated = await atlasApi<PersonalWorkspace>(
                          `/workspaces/${current.id}`,
                          "PATCH",
                          { name },
                        );
                        setItems((previous) =>
                          previous.map((item) =>
                            item.id === updated.id ? updated : item,
                          ),
                        );
                        setName(updated.name);
                        setMessage("Workspace renamed.");
                      });
                    }}
                  >
                    <label htmlFor="rename-workspace">Workspace name</label>
                    <div className="workspace-form-row">
                      <input
                        id="rename-workspace"
                        value={name}
                        onChange={(event) => setName(event.target.value)}
                        required
                        maxLength={100}
                        disabled={busy}
                      />
                      <button
                        className="button"
                        disabled={
                          busy || !name.trim() || name.trim() === current.name
                        }
                      >
                        Rename
                      </button>
                      <button
                        className="text-link danger-action"
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setConfirmation("");
                          setError("");
                          dialog.current?.showModal();
                        }}
                      >
                        Delete workspace
                      </button>
                    </div>
                  </form>
                )}
              </div>
            )}
            <form className="create-workspace" onSubmit={create}>
              <label htmlFor="new-workspace">Create a workspace</label>
              <div className="workspace-form-row">
                <input
                  id="new-workspace"
                  name="workspace_name"
                  placeholder="A new field of inquiry"
                  required
                  maxLength={100}
                  disabled={busy}
                />
                <button className="button" disabled={busy}>
                  Create workspace
                </button>
              </div>
            </form>
          </>
        )}
        {error && (
          <div role="alert" className="form-error">
            <p>{error}</p>
            <button
              className="text-link"
              disabled={busy}
              onClick={() => {
                setError("");
                setLoading(true);
                setAttempt(attempt + 1);
              }}
            >
              Reload workspaces
            </button>
          </div>
        )}
        <p role="status" className="field-help">
          {busy ? "Saving changes…" : message}
        </p>
        <dialog
          ref={dialog}
          className="confirm-dialog"
          aria-labelledby="delete-title"
          onCancel={(event) => {
            if (busy) event.preventDefault();
          }}
        >
          <h2 id="delete-title">Delete this workspace?</h2>
          <p>
            This permanently deletes <strong>{current?.name}</strong>, its
            memberships, sources, and stored originals.
          </p>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (!current) return;
              run(async () => {
                await atlasApi(`/workspaces/${current.id}`, "DELETE", {
                  confirmation,
                });
                const remaining = items.filter(
                  (item) => item.id !== current.id,
                );
                setItems(remaining);
                select(remaining[0]);
                dialog.current?.close();
                setMessage("Workspace deleted.");
              });
            }}
          >
            <label htmlFor="delete-confirmation">
              Type the workspace name to confirm
            </label>
            <input
              id="delete-confirmation"
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
              autoComplete="off"
              disabled={busy}
            />
            {error && (
              <p role="alert" className="form-error">
                {error}
              </p>
            )}
            <div className="workspace-form-row">
              <button
                type="button"
                className="text-link"
                disabled={busy}
                onClick={() => dialog.current?.close()}
              >
                Cancel
              </button>
              <button
                className="button"
                disabled={busy || confirmation !== current?.name}
              >
                Permanently delete
              </button>
            </div>
          </form>
        </dialog>
      </section>
      {current ? (
        <SourceLibrary
          key={current.id}
          workspaceId={current.id}
          workspaceName={current.name}
          owner={current.owner_id === user.id}
        />
      ) : (
        emptyLibrary
      )}
    </>
  );
}
