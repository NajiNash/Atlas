"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowUpRight, Square, Sparkles, Plus } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { ApiError, atlasApi } from "./atlas-api";
import { readChatStream, type ChatCitation } from "./chat-stream";

interface Inquiry { id: string; title: string }
interface Turn {
  id: string;
  question: string;
  answer: string | null;
  status: string;
  outcome: string | null;
  citations: ChatCitation[];
}
interface ResearchSource {
  id: string; title: string; status: string;
  indexing?: { status: string } | null;
}
interface ModelConfig { provider: string; model: string; available: boolean }

export function Answer({
  text, citations, onCitation,
}: {
  text: string; citations: ChatCitation[];
  onCitation: (citation: ChatCitation, button: HTMLButtonElement) => void;
}) {
  return (
    <div className="research-answer">
      {text.split(/(\[S\d+\])/).map((part, index) => {
        const citation = citations.find((item) => `[${item.label}]` === part);
        return citation ? (
          <button key={index} className="citation-link"
            aria-label={`Inspect ${citation.label}, ${citation.title}${citation.page_number ? `, page ${citation.page_number}` : ""}`}
            onClick={(event) => onCitation(citation, event.currentTarget)}>
            {part}
          </button>
        ) : <span key={index}>{part}</span>;
      })}
    </div>
  );
}

export function ResearchAssistant({
  workspaceId, sources, onExpired, onCitation,
}: {
  workspaceId: string; sources: ResearchSource[];
  onExpired: () => void;
  onCitation: (citation: ChatCitation, button: HTMLButtonElement) => void;
}) {
  const base = `/workspaces/${workspaceId}`;
  const router = useRouter();
  const params = useSearchParams();
  const active = params.get("inquiry") || "";
  function setActive(id: string) {
    const next = new URLSearchParams({ workspace: workspaceId });
    if (id) next.set("inquiry", id);
    router.replace(`/workspace?${next.toString()}`, { scroll: false });
  }
  const [inquiries, setInquiries] = useState<Inquiry[]>([]);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [config, setConfig] = useState<ModelConfig | null>(null);
  const [question, setQuestion] = useState("");
  const [title, setTitle] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(Boolean(active));
  const [draft, setDraft] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [mutating, setMutating] = useState(false);
  const [settlingTurn, setSettlingTurn] = useState<string | null>(null);
  const stream = useRef<AbortController | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);

  function report(cause: unknown) {
    if (cause instanceof ApiError && cause.status === 401) onExpired();
    else setError(cause instanceof Error ? cause.message : "Atlas could not connect.");
  }

  useEffect(() => () => stream.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([
      atlasApi<Inquiry[]>(`${base}/conversations`, "GET", undefined, controller.signal),
      atlasApi<ModelConfig>(`${base}/chat/config`, "GET", undefined, controller.signal),
    ]).then(([items, model]) => {
      if (controller.signal.aborted) return;
      setInquiries(items); setConfig(model);
    }).catch((cause: unknown) => {
      if (controller.signal.aborted) return;
      if (cause instanceof ApiError && cause.status === 401) onExpired();
      else setError(cause instanceof Error ? cause.message : "Atlas could not connect.");
    });
    return () => controller.abort();
  }, [base, onExpired, refresh]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void atlasApi<{ conversation: Inquiry; turns: Turn[] }>(
      `${base}/conversations/${active}`, "GET", undefined, controller.signal,
    ).then((value) => {
      if (!controller.signal.aborted) {
        setTurns(value.turns); setTitle(value.conversation.title);
      }
    }).catch((cause: unknown) => {
      if (controller.signal.aborted) return;
      if (cause instanceof ApiError && cause.status === 401) onExpired();
      else { setTurns([]); setError("This inquiry is unavailable. Refresh your workspace."); }
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [active, base, onExpired, refresh]);

  useEffect(() => {
    if (busy || !settlingTurn || !turns.some((turn) =>
      turn.id === settlingTurn && turn.status === "generating")) return;
    // Transport cancellation can reach the server just after the first history refresh.
    const timer = setTimeout(() => setRefresh((current) => current + 1), 1000);
    return () => clearTimeout(timer);
  }, [busy, settlingTurn, turns]);

  function choose(id: string) {
    stream.current?.abort();
    setBusy(false); setDraft(""); setTurns([]); setError(""); setStatus("");
    setSettlingTurn(null);
    setActive(id);
    if (id && id === active) setRefresh((value) => value + 1);
    setLoading(Boolean(id));
    if (!id) setTitle("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (stream.current || !question.trim() || loading) return;
    const controller = new AbortController();
    stream.current = controller;
    setBusy(true); setDraft(""); setError(""); setStatus("Opening inquiry");
    setSettlingTurn(null);
    const value = question.trim();
    let id = active;
    let turnId: string | null = null;
    try {
      if (!id) {
        const created = await atlasApi<Inquiry>(
          `${base}/conversations`, "POST", {}, controller.signal,
        );
        id = created.id;
        setInquiries((items) => [created, ...items]);
        setActive(id); setTitle(created.title);
        setLoading(true);
      }
      const response = await fetch(`/api/atlas${base}/chat/stream`, {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Atlas-CSRF": "1" },
        body: JSON.stringify({
          conversation_id: id, request_id: crypto.randomUUID(),
          question: value, source_ids: selected,
        }),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(185000)]),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new ApiError(response.status, body?.error?.message || "Atlas could not start this answer.");
      }
      let complete = false;
      await readChatStream(response, (event) => {
        if (event.type === "metadata") turnId = event.turn_id || null;
        if (event.type === "status") setStatus((event.message || "Working with evidence") +
          (event.incomplete_sources ? ` · ${event.incomplete_sources} source(s) awaiting indexing` : ""));
        if (event.type === "delta") setDraft((text) => text + (event.text || ""));
        if (event.type === "error") throw new Error(event.message || "The answer was interrupted.");
        if (event.type === "done") complete = true;
      });
      if (!complete) throw new Error("The answer was interrupted. Retry your question.");
      setQuestion(""); setDraft(""); setStatus("Answer saved");
      setLoading(true);
      setRefresh((current) => current + 1);
    } catch (cause) {
      setDraft("");
      if (controller.signal.aborted) setStatus("Generation stopped. Your question is ready to retry.");
      else {
        setStatus("Generation failed. Your question is ready to retry.");
        report(cause);
      }
      // A newly opened inquiry can have cached the claimed, generating turn.
      // Error frames are emitted after the server commits its terminal state.
      if (id) {
        setSettlingTurn(turnId);
        setLoading(true);
        setRefresh((current) => current + 1);
      }
    } finally {
      stream.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function manage(method: "PATCH" | "DELETE") {
    if (!active || mutating || busy) return;
    setMutating(true); setError("");
    try {
      await atlasApi(`${base}/conversations/${active}`, method,
        method === "PATCH" ? { title: title.trim() } : {});
      if (method === "DELETE") { choose(""); dialog.current?.close(); }
      setRefresh((value) => value + 1);
    } catch (cause) { report(cause); }
    finally { setMutating(false); }
  }

  return (
    <section id="research-assistant" className="research-assistant" aria-labelledby="research-title">
      <header className="research-heading">
        <div><span className="eyebrow">05 / THE RESEARCH DESK</span>
          <h3 id="research-title">Ask a better question.</h3>
          <p className="muted">Follow an idea through your sources. Inspect the passages behind each answer.</p>
        </div>
        <Sparkles size={30} aria-hidden="true" />
      </header>
      <p className="research-provider mono" role="status">
        {config ? `${config.provider === "hosted" ? "Hosted" : config.provider === "ollama" ? "Local" : "Test fixture"} · ${config.model}${config.available ? "" : " · Model unavailable"}` : "Checking model availability…"}
      </p>
      {config?.provider === "hosted" && <p className="field-help">
        Selected source excerpts and recent conversation context will be sent to the configured hosted provider.
      </p>}
      <div className="research-layout">
        <aside className="inquiry-navigation" aria-label="Private inquiries">
          <button type="button" className="text-link" onClick={() => choose("")} disabled={busy}>
            <Plus size={14} aria-hidden="true" /> New inquiry
          </button>
          <p className="field-help">Private to your account</p>
          <ul>{inquiries.map((item) => <li key={item.id}>
            <button type="button" aria-current={active === item.id ? "page" : undefined}
              disabled={busy} onClick={() => choose(item.id)}>{item.title}</button>
          </li>)}</ul>
        </aside>
        <div className="research-main">
          {active && <form className="inquiry-settings" onSubmit={(event) => {
            event.preventDefault(); void manage("PATCH");
          }}>
            <label className="sr-only" htmlFor="inquiry-title">Inquiry title</label>
            <input id="inquiry-title" value={title} maxLength={100} required disabled={busy}
              onChange={(event) => setTitle(event.target.value)} />
            <button className="text-link" disabled={busy || mutating || !title.trim()}>Rename inquiry</button>
            <button type="button" className="text-link danger-action" disabled={busy || mutating}
              onClick={() => dialog.current?.showModal()}>Delete inquiry</button>
          </form>}
          {loading ? <p role="status">Loading your inquiry…</p> : (
            <div className="research-transcript" aria-label="Conversation">
              {turns.length === 0 && !busy && <div className="research-empty">
                <span className="eyebrow">BEGIN WITH CURIOSITY</span>
                <p>Ask for an explanation, compare sources, or explore a document’s main ideas.</p>
                <div className="research-examples">
                  {["Summarize the main ideas in this document.", "What are the most interesting insights?"].map((example) =>
                    <button className="text-link" key={example} onClick={() => setQuestion(example)}>{example}</button>)}
                </div>
              </div>}
              {turns.map((turn) => <article className="research-turn" key={turn.id}>
                <span className="eyebrow">YOUR INQUIRY</span><p className="research-question">{turn.question}</p>
                <span className="eyebrow">ATLAS / SOURCE NOTES</span>
                {turn.status === "complete" && turn.answer ? (
                  <>
                    <Answer text={turn.answer} citations={turn.citations} onCitation={onCitation} />
                    {turn.citations.length > 0 && <p className="field-help">
                      {turn.outcome === "overview" ? "Based on sampled excerpts. " : ""}
                      Inspect references to assess whether the passages support the answer.</p>}
                  </>
                ) : <p className="field-help">{turn.outcome === "evidence_removed"
                  ? "This answer was removed because its source evidence is no longer available."
                  : turn.status === "generating" ? (turn.id === settlingTurn
                    ? "Checking the saved status of this interrupted answer…"
                    : "This answer is still in progress. Reload after it finishes.")
                    : "This answer did not finish. Ask the question again to retry."}</p>}
              </article>)}
              {busy && <article className="research-turn" aria-busy="true">
                <span className="eyebrow">WRITING / PROVISIONAL</span>
                <p className="research-answer">{draft || "Finding the relevant passages…"}</p>
                <p className="field-help">References are checked when the answer finishes.</p>
              </article>}
            </div>
          )}
          <fieldset className="research-sources" disabled={busy}>
            <legend>Sources for this inquiry</legend>
            <button type="button" className="text-link" onClick={() => setSelected([])}>
              {selected.length ? "Use all workspace sources" : "All workspace sources selected"}
            </button>
            <details><summary>Choose documents {selected.length ? `(${selected.length} selected)` : ""}</summary>
              <p className="field-help">Select up to eight. These are the sources on the current library page.</p>
              {sources.map((source) => <label key={source.id}>
                <input type="checkbox" checked={selected.includes(source.id)}
                  disabled={source.indexing?.status !== "indexed" || (selected.length >= 8 && !selected.includes(source.id))}
                  onChange={(event) => setSelected((items) => event.target.checked
                    ? [...items, source.id] : items.filter((id) => id !== source.id))} />
                <span>{source.title}<small>{source.indexing?.status === "indexed"
                  ? "Index ready" : source.indexing?.status === "failed"
                    ? "Index failed. Retry from the source library."
                    : source.status !== "ready" ? `Extraction ${source.status}`
                      : "Awaiting a complete index"}</small></span>
              </label>)}
            </details>
          </fieldset>
          <form onSubmit={submit} className="research-composer">
            <label htmlFor="research-question">Your question</label>
            <textarea id="research-question" value={question} maxLength={500} required rows={3}
              aria-describedby="research-limit" disabled={busy}
              placeholder="What does the source help you understand?"
              onChange={(event) => setQuestion(event.target.value)} />
            <div className="research-submit-row">
              <p id="research-limit" className="field-help">Up to 500 characters · Evidence from this workspace</p>
              {busy ? <button key="stop" type="button" className="button" onClick={() => {
                stream.current?.abort(); setBusy(false); setDraft(""); setStatus("Generation stopped.");
              }}><Square size={13} aria-hidden="true" /> Stop generation</button>
                : <button key="ask" type="submit" className="button" disabled={!question.trim() || loading}>
                  Ask Atlas <ArrowUpRight size={16} aria-hidden="true" /></button>}
            </div>
          </form>
          <p role="status" className="field-help research-status">{status}</p>
          {error && <p role="alert" className="form-error">{error}</p>}
        </div>
      </div>
      <dialog ref={dialog} className="confirm-dialog" aria-labelledby="delete-inquiry-title">
        <h3 id="delete-inquiry-title">Delete this inquiry?</h3>
        <p>Its questions, answers and references will be removed.</p>
        <div className="workspace-form-row">
          <button className="text-link" disabled={mutating} onClick={() => dialog.current?.close()}>Cancel</button>
          <button className="button" disabled={mutating} onClick={() => void manage("DELETE")}>Permanently delete inquiry</button>
        </div>
      </dialog>
    </section>
  );
}
