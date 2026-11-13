"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, FileText, Globe2 } from "lucide-react";
import { ApiError, atlasApi } from "./atlas-api";
import { SemanticSearch } from "./semantic-search";
import { ResearchAssistant } from "./research-assistant";
import { ResearchRuns } from "./research-runs";

interface Source {
  id: string;
  kind: "pdf" | "url";
  title: string;
  status: "queued" | "processing" | "ready" | "failed";
  original_filename: string | null;
  original_url: string | null;
  final_url: string | null;
  error_message: string | null;
  page_count: number | null;
  chunk_count: number;
  character_count: number;
  attempts: number;
  indexing?: {
    status: "pending" | "processing" | "indexed" | "failed";
    indexed_chunks: number;
    error_code: string | null;
  } | null;
}

interface Chunk {
  id: string;
  ordinal: number;
  text: string;
  page_number: number | null;
}

interface Page<T> {
  items: T[];
  next_offset: number | null;
  pending: number;
  indexing_pending?: number;
}

const pageSize = 12;
const excerptSize = 10;
const statusLabels = {
  queued: "Queued",
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
};
const pdfLimit = 20 * 1024 ** 2;

function count(value: number, unit: string): string {
  return `${value.toLocaleString()} ${unit}${value === 1 ? "" : "s"}`;
}

function expired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

function messageFor(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Atlas could not connect. Try again.";
}

function SourcePreview({
  source,
  base,
  onClose,
  onExpired,
  initialOffset = 0,
}: {
  source: Source;
  base: string;
  onClose: () => void;
  onExpired: () => void;
  initialOffset?: number;
}) {
  const [offset, setOffset] = useState(initialOffset);
  const [page, setPage] = useState<Page<Chunk> | null>(null);
  const [error, setError] = useState("");
  const title = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    title.current?.focus();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    atlasApi<Page<Chunk>>(
      `${base}/${source.id}/chunks?offset=${offset}&limit=${excerptSize}`,
      "GET",
      undefined,
      controller.signal,
    )
      .then((value) => {
        if (!controller.signal.aborted) setPage(value);
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        if (expired(cause)) {
          setPage(null);
          onExpired();
        } else setError(messageFor(cause));
      });
    return () => controller.abort();
  }, [base, offset, onExpired, source.id]);

  function navigate(next: number) {
    setPage(null);
    setError("");
    setOffset(next);
  }

  return (
    <section className="source-preview" aria-labelledby="source-preview-title">
      <div className="library-heading">
        <div>
          <span className="eyebrow">EXTRACTION RECORD</span>
          <h3 id="source-preview-title" ref={title} tabIndex={-1}>
            {source.title}
          </h3>
        </div>
        <button type="button" className="text-link" onClick={onClose}>
          Close excerpts
        </button>
      </div>
      <p className="field-help">
        Plaintext excerpts · {source.chunk_count} in source order
      </p>
      {error ? (
        <p role="alert" className="form-error">
          {error}
        </p>
      ) : page ? (
        <>
          <ol className="excerpt-list">
            {page.items.map((chunk) => (
              <li key={chunk.id}>
                <span className="eyebrow">
                  EXCERPT {String(chunk.ordinal + 1).padStart(2, "0")}
                  {chunk.page_number !== null && ` / PAGE ${chunk.page_number}`}
                </span>
                <p>{chunk.text}</p>
              </li>
            ))}
          </ol>
          <div className="library-pagination">
            <button
              className="text-link"
              disabled={offset === 0}
              onClick={() => navigate(Math.max(0, offset - excerptSize))}
            >
              Previous excerpts
            </button>
            <button
              className="text-link"
              disabled={page.next_offset === null}
              onClick={() => navigate(page.next_offset!)}
            >
              Next excerpts
            </button>
          </div>
        </>
      ) : (
        <p role="status" className="field-help">
          Loading excerpts…
        </p>
      )}
    </section>
  );
}

interface SourceLibraryProps {
  workspaceId: string;
  workspaceName: string;
  owner: boolean;
}

export function SourceLibrary(props: SourceLibraryProps) {
  return <WorkspaceSourceLibrary key={props.workspaceId} {...props} />;
}

function WorkspaceSourceLibrary({ workspaceId, workspaceName, owner }: SourceLibraryProps) {
  const router = useRouter();
  const base = `/workspaces/${workspaceId}/sources`;
  const [page, setPage] = useState<Page<Source> | null>(null);
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [searchVersion, setSearchVersion] = useState(0);
  const [pollEnded, setPollEnded] = useState(false);
  const [listError, setListError] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [signedOut, setSignedOut] = useState(false);
  const [preview, setPreview] = useState<{
    source: Source; ordinal: number; trigger: HTMLButtonElement; version: number;
  } | null>(null);
  const [deleting, setDeleting] = useState<Source | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const action = useRef<AbortController | null>(null);
  const previewVersion = useRef(0);
  const previewRequest = useRef<{ sourceId: string; controller: AbortController } | null>(null);
  const cancelPreviewRequest = useCallback((sourceId?: string) => {
    const pending = previewRequest.current;
    if (pending && (sourceId === undefined || pending.sourceId === sourceId)) {
      previewRequest.current = null;
      pending.controller.abort();
    }
  }, []);
  const handleExpired = useCallback(() => {
    action.current?.abort();
    cancelPreviewRequest();
    setPage(null);
    setPreview(null);
    setSignedOut(true);
    if (dialog.current?.open) dialog.current.close();
    router.replace("/login?expired=1");
  }, [cancelPreviewRequest, router]);

  useLayoutEffect(() => () => cancelPreviewRequest(), [cancelPreviewRequest]);
  useEffect(() => () => action.current?.abort(), []);
  useEffect(() => {
    if (signedOut) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let checks = 0;
    async function load() {
      try {
        const value = await atlasApi<Page<Source>>(
          `${base}?offset=${offset}&limit=${pageSize}`,
          "GET",
          undefined,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setListError("");
        setPage(value);
        if (value.pending > 0 || (value.indexing_pending ?? 0) > 0) {
          if (checks++ < 120) timer = setTimeout(load, 2000);
          else setPollEnded(true);
        }
      } catch (cause) {
        if (controller.signal.aborted) return;
        if (expired(cause)) {
          handleExpired();
        } else setListError(messageFor(cause));
      }
    }
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [base, handleExpired, offset, refresh, signedOut]);

  function reload(nextOffset = offset) {
    setOffset(nextOffset);
    setListError("");
    setPollEnded(false);
    setRefresh((value) => value + 1);
  }

  async function mutate(
    path: string,
    method: string,
    data: unknown,
    success: () => void,
  ) {
    if (action.current || signedOut) return;
    const controller = new AbortController();
    action.current = controller;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await atlasApi(path, method, data, controller.signal);
      if (!controller.signal.aborted) success();
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (expired(cause)) {
        handleExpired();
      } else setError(messageFor(cause));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      action.current = null;
    }
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file =
      form.querySelector<HTMLInputElement>('input[name="file"]')?.files?.[0];
    if (!(file instanceof File) || file.size === 0 || file.size > pdfLimit) {
      setError("Choose a nonempty PDF up to 20 MiB.");
      return;
    }
    const data = new FormData();
    data.set("file", file);
    await mutate(`${base}/upload`, "POST", data, () => {
      form.reset();
      setMessage("PDF added to the processing queue.");
      reload(0);
    });
  }

  async function addUrl(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const url = String(new FormData(form).get("url")).trim();
    if (!/^https?:\/\//i.test(url)) {
      setError("Enter a public HTTP or HTTPS webpage URL.");
      return;
    }
    await mutate(`${base}/url`, "POST", { url }, () => {
      form.reset();
      setMessage("Webpage added to the processing queue.");
      reload(0);
    });
  }

  async function inspectPassage(
    { source_id, ordinal }: { source_id: string; ordinal: number },
    trigger: HTMLButtonElement,
  ) {
    cancelPreviewRequest();
    const pending = { sourceId: source_id, controller: new AbortController() };
    previewRequest.current = pending;
    try {
      const source = await atlasApi<Source>(
        `${base}/${source_id}`, "GET", undefined, pending.controller.signal,
      );
      if (previewRequest.current === pending) {
        setError("");
        openPreview(source, ordinal, trigger);
      }
    } catch (cause) {
      if (previewRequest.current !== pending) return;
      if (expired(cause)) handleExpired();
      else {
        setPreview(null);
        setSearchVersion((value) => value + 1);
        setError("This source passage is no longer available.");
      }
    } finally {
      if (previewRequest.current === pending) previewRequest.current = null;
    }
  }

  function openPreview(source: Source, ordinal: number, trigger: HTMLButtonElement) {
    setPreview({ source, ordinal, trigger, version: ++previewVersion.current });
  }

  if (signedOut) return <p role="status">Returning to login…</p>;
  return (
    <section
      id="source-library"
      className="source-library"
      aria-labelledby="library-title"
    >
      <header className="library-heading">
        <div>
          <span className="eyebrow">03 / SOURCE INDEX</span>
          <h2 id="library-title">Source library</h2>
          <p className="muted">{workspaceName}</p>
        </div>
        <button type="button" className="text-link" onClick={() => reload()}>
          Refresh sources
        </button>
      </header>
      <ResearchAssistant key={`chat-${searchVersion}`} workspaceId={workspaceId}
        sources={page?.items ?? []} onExpired={handleExpired}
        onCitation={inspectPassage} />
      <ResearchRuns key={`runs-${searchVersion}`} workspaceId={workspaceId}
        sources={page?.items ?? []} onExpired={handleExpired} onCitation={inspectPassage} />
      <SemanticSearch key={`${workspaceId}-${searchVersion}`} workspaceId={workspaceId}
        onExpired={handleExpired} onInspect={inspectPassage} />
      {owner && (
        <div className="library-intake">
          <form onSubmit={upload}>
            <label htmlFor="source-pdf">
              <FileText size={16} /> Text-based PDF
            </label>
            <input
              id="source-pdf"
              type="file"
              name="file"
              accept=".pdf,application/pdf"
              required
              disabled={busy}
              aria-describedby="pdf-limits"
            />
            <p id="pdf-limits" className="field-help">
              Up to 20 MiB. Selectable text required.
            </p>
            <button className="button" disabled={busy}>
              Upload PDF <ArrowRight size={14} />
            </button>
          </form>
          <form onSubmit={addUrl}>
            <label htmlFor="source-url">
              <Globe2 size={16} /> Public webpage
            </label>
            <input
              id="source-url"
              name="url"
              type="url"
              placeholder="https://example.org/article"
              required
              maxLength={2048}
              disabled={busy}
              aria-describedby="url-limits"
            />
            <p id="url-limits" className="field-help">
              Atlas extracts the page’s readable static text.
            </p>
            <button className="button" disabled={busy}>
              Add webpage <ArrowRight size={14} />
            </button>
          </form>
        </div>
      )}
      <p role="status" className="library-status">
        {busy
          ? "Submitting source request…"
          : [
              message,
              page
                ? page.pending
                  ? `${count(page.pending, "source")} awaiting or undergoing processing.`
                  : "No sources processing."
                : listError
                  ? ""
                  : "Loading sources…",
              pollEnded
                ? "Automatic refresh paused. Use Refresh sources to check again."
                : "",
              page?.indexing_pending
                ? `${count(page.indexing_pending, "source")} awaiting or undergoing search indexing.`
                : "",
            ]
              .filter(Boolean)
              .join(" ")}
      </p>
      {listError && (
        <p role="alert" className="form-error">
          {listError}
        </p>
      )}
      {error && !deleting && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      {page && page.items.length === 0 && (
        <div className="library-empty">
          <span className="eyebrow">UNEXPLORED TERRITORY</span>
          <h3>No sources in this workspace yet.</h3>
          <p className="muted">
            {owner
              ? "Add a PDF or a public webpage to start your index."
              : "Sources added by the workspace owner will appear here."}
          </p>
        </div>
      )}
      {page && page.items.length > 0 && (
        <ul className="source-list">
          {page.items.map((item, index) => (
            <li key={item.id} className="source-entry">
              <div className="source-number mono" aria-hidden="true">
                {String(offset + index + 1).padStart(2, "0")}
              </div>
              <div className="source-info">
                <div className="source-type mono">
                  {item.kind === "pdf" ? "PDF" : "WEBPAGE"}
                </div>
                <h3>{item.title}</h3>
                {item.original_url && (
                  <p className="field-help">{item.original_url}</p>
                )}
                {item.final_url && item.final_url !== item.original_url && (
                  <p className="field-help">Final URL · {item.final_url}</p>
                )}
                {item.status === "ready" && (
                  <p className="field-help">
                    {item.page_count !== null && `${count(item.page_count, "page")} · `}
                    {count(item.chunk_count, "excerpt")} ·{" "}
                    {count(item.character_count, "character")}
                  </p>
                )}
                {item.error_message && (
                  <p className="form-error">
                    {item.error_message} Attempt {item.attempts}.
                  </p>
                )}
                {item.indexing && (
                  <p className={item.indexing.status === "failed" ? "form-error" : "field-help"}>
                    {item.indexing.status === "indexed"
                      ? "Search index ready."
                      : `${item.indexing.indexed_chunks} of ${item.chunk_count} excerpts indexed. ${
                          item.indexing.status === "failed"
                            ? "Indexing stopped after repeated failures."
                            : item.indexing.error_code
                              ? "Indexing interrupted. Atlas will retry."
                              : "Indexing in progress or queued."
                        }`}
                  </p>
                )}
                <div className="source-actions">
                  {item.status === "ready" && (
                    <button
                      className="text-link"
                      onClick={(event) => {
                        cancelPreviewRequest();
                        openPreview(item, 0, event.currentTarget);
                      }}
                    >
                      Read excerpts
                      <span className="sr-only"> from {item.title}</span>
                    </button>
                  )}
                  {owner && item.indexing?.status === "failed" && (
                    <button
                      className="text-link"
                      disabled={busy}
                      onClick={() =>
                        mutate(`${base}/${item.id}/reindex`, "POST", {}, () => {
                          setMessage("Search indexing queued again.");
                          setSearchVersion((value) => value + 1);
                          reload();
                        })
                      }
                    >
                      Retry indexing<span className="sr-only"> {item.title}</span>
                    </button>
                  )}
                  {owner && item.status === "failed" && (
                    <button
                      className="text-link"
                      disabled={busy}
                      onClick={() =>
                        mutate(`${base}/${item.id}/retry`, "POST", {}, () => {
                          setMessage("Source queued again.");
                          reload();
                        })
                      }
                    >
                      Retry<span className="sr-only"> {item.title}</span>
                    </button>
                  )}
                  {owner && (
                    <button
                      className="text-link danger-action"
                      disabled={busy}
                      onClick={() => {
                        setError("");
                        setDeleting(item);
                        dialog.current?.showModal();
                      }}
                    >
                      Delete source
                      <span className="sr-only"> {item.title}</span>
                    </button>
                  )}
                </div>
              </div>
              <span className={`source-state source-state-${item.status} mono`}>
                {statusLabels[item.status]}
              </span>
            </li>
          ))}
        </ul>
      )}
      {page && (offset > 0 || page.next_offset !== null) && (
        <div className="library-pagination">
          <button
            className="text-link"
            disabled={offset === 0}
            onClick={() => {
              setPage(null);
              reload(Math.max(0, offset - pageSize));
            }}
          >
            Previous sources
          </button>
          <button
            className="text-link"
            disabled={page.next_offset === null}
            onClick={() => {
              setPage(null);
              reload(page.next_offset!);
            }}
          >
            Next sources
          </button>
        </div>
      )}
      {preview && (
        <SourcePreview
          key={preview.version}
          source={preview.source}
          initialOffset={preview.ordinal}
          base={base}
          onExpired={handleExpired}
          onClose={() => {
            cancelPreviewRequest();
            setPreview(null);
            preview.trigger.focus();
          }}
        />
      )}
      <dialog
        ref={dialog}
        className="confirm-dialog source-dialog"
        aria-labelledby="delete-source-title"
        onClose={() => {
          if (!dialog.current?.open) {
            setDeleting(null);
            setError("");
          }
        }}
        onCancel={(event) => {
          if (busy) event.preventDefault();
        }}
      >
        <h3 id="delete-source-title">Delete this source?</h3>
        <p>
          Atlas will remove <strong>{deleting?.title}</strong>, its extracted
          text, and any stored original.
        </p>
        {error && (
          <p role="alert" className="form-error">
            {error}
          </p>
        )}
        <div className="workspace-form-row">
          <button
            className="text-link"
            disabled={busy}
            onClick={() => dialog.current?.close()}
          >
            Cancel
          </button>
          <button
            className="button"
            disabled={busy}
            onClick={() => {
              if (!deleting) return;
              cancelPreviewRequest(deleting.id);
              void mutate(`${base}/${deleting.id}`, "DELETE", {}, () => {
                cancelPreviewRequest(deleting.id);
                setPreview((current) => current?.source.id === deleting.id ? null : current);
                dialog.current?.close();
                setMessage("Source deleted.");
                setSearchVersion((value) => value + 1);
                reload(0);
              });
            }}
          >
            Permanently delete source
          </button>
        </div>
      </dialog>
    </section>
  );
}
