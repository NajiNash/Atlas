"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ApiError, atlasApi } from "./atlas-api";
import type { ChatCitation } from "./chat-stream";
import { Answer } from "./research-assistant";

type Stage = "queued" | "planning" | "retrieving" | "synthesizing" |
  "completed" | "insufficient_evidence" | "failed" | "cancelled";
const labels: Record<Stage, string> = {
  queued: "Queued", planning: "Planning", retrieving: "Searching sources",
  synthesizing: "Writing report", completed: "Completed",
  insufficient_evidence: "Insufficient evidence", failed: "Failed", cancelled: "Cancelled",
};
const activeStages: Stage[] = ["queued", "planning", "retrieving", "synthesizing"];
const errors: Record<string, string> = {
  evidence_removed: "A source excerpt changed or was removed. Start a new run with current sources.",
  access_revoked: "Workspace access changed before the run could finish.",
  deadline: "The run reached its time limit. Start a new run to retry.",
  interrupted: "The worker was interrupted. Start a new run to retry.",
  queue_expired: "The run expired while waiting. Start a new run to retry.",
  invalid_citations: "Atlas could not verify the report’s citations. Try a more focused question.",
};

interface SourceOption {
  id: string; title: string; status: string; indexing?: { status: string } | null;
}
interface Summary { id: string; question: string; status: Stage; outcome: string | null }
interface Claim { kind: "finding" | "inference" | "disagreement"; text: string; evidence_ids: string[] }
type Excerpt = Omit<ChatCitation, "label">;
interface Run extends Summary {
  plan: string[];
  stages: { status: Stage; at: string }[];
  steps: { tool: string; query: string; subquestion: string | null;
    rerank_status: string; passages: Excerpt[] }[];
  report: { answer: Claim[]; findings: Claim[]; gaps: string[] } | null;
  citations: ChatCitation[];
}
type Inspect = (citation: ChatCitation, button: HTMLButtonElement) => void;

function Findings({ claims, citations, onCitation }: {
  claims: Claim[]; citations: ChatCitation[]; onCitation: Inspect;
}) {
  return <ul>{claims.map((claim, index) => <li key={index}>
    {claim.kind !== "finding" && <strong>{claim.kind === "inference" ? "Inference" : "Disagreement"} </strong>}
    <Answer text={claim.text + " " + claim.evidence_ids.map((label) => `[${label}]`).join(" ")}
      citations={citations} onCitation={onCitation} />
  </li>)}</ul>;
}

export function ResearchRuns({ workspaceId, sources, onExpired, onCitation }: {
  workspaceId: string; sources: SourceOption[]; onExpired: () => void; onCitation: Inspect;
}) {
  const router = useRouter();
  const params = useSearchParams();
  const selectedRun = params.get("run") ?? "";
  const base = `/workspaces/${workspaceId}/research-runs`;
  const [history, setHistory] = useState<Summary[] | null>(null);
  const [catalog, setCatalog] = useState<SourceOption[]>([]);
  const [run, setRun] = useState<Run | null>(null);
  const [question, setQuestion] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const request = useRef<{ key: string; id: string } | null>(null);
  const mutation = useRef<AbortController | null>(null);
  const detail = run?.id === selectedRun ? run : null;
  const displayedError = error || loadError;
  const available = new Map([...catalog, ...sources].map((source) => [source.id, source]));
  const indexed = Array.from(available.values()).filter((source) =>
    source.status === "ready" && source.indexing?.status === "indexed");
  const selectedAvailable = selected.every((id) => indexed.some((source) => source.id === id));

  function open(id: string) {
    setError("");
    setLoadError("");
    const next = new URLSearchParams(params.toString());
    next.set("run", id);
    router.replace(`/workspace?${next}`, { scroll: false });
  }

  useEffect(() => () => mutation.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    async function loadSources() {
      const items: SourceOption[] = [];
      let offset: number | null = 0;
      // Workspace capacity is at most 100, and the source endpoint serves 50 at a time.
      for (let page = 0; page < 2 && offset !== null; page++) {
        const value: { items: SourceOption[]; next_offset: number | null } = await atlasApi(
          `/workspaces/${workspaceId}/sources?offset=${offset}&limit=50`,
          "GET", undefined, controller.signal,
        );
        items.push(...value.items);
        offset = value.next_offset;
      }
      if (!controller.signal.aborted) setCatalog(items);
    }
    void loadSources().catch((cause: unknown) => {
      if (controller.signal.aborted) return;
      if (cause instanceof ApiError && cause.status === 401) onExpired();
      else setError("Atlas could not load all source choices. Refresh runs to retry.");
    });
    return () => controller.abort();
  }, [workspaceId, onExpired, refresh]);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let retryDelay = 2000;
    async function load() {
      try {
        const [items, value] = await Promise.all([
          atlasApi<Summary[]>(base, "GET", undefined, controller.signal),
          selectedRun ? atlasApi<Run>(`${base}/${selectedRun}`, "GET", undefined, controller.signal) : null,
        ]);
        if (controller.signal.aborted) return;
        retryDelay = 2000;
        setLoadError("");
        setHistory(items);
        setRun(value);
        if (value && activeStages.includes(value.status)) timer = setTimeout(load, 2000);
      } catch (cause) {
        if (controller.signal.aborted) return;
        if (cause instanceof ApiError && cause.status === 401) {
          onExpired();
          return;
        }
        const retryable = cause instanceof ApiError
          ? cause.status === 408 || cause.status === 429 || cause.status >= 500
          : cause instanceof TypeError || (cause instanceof DOMException && cause.name === "TimeoutError");
        if (selectedRun && retryable) {
          setLoadError("Could not refresh research status. Retrying…");
          timer = setTimeout(load, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 8000);
          return;
        }
        if (cause instanceof ApiError && (cause.status === 403 || cause.status === 404)) setRun(null);
        setLoadError(cause instanceof Error ? cause.message : "Atlas could not load research runs.");
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [base, onExpired, refresh, selectedRun]);

  async function mutate(operation: (signal: AbortSignal) => Promise<void>) {
    if (mutation.current) return;
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(true);
    setError("");
    try {
      await operation(controller.signal);
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (cause instanceof ApiError && cause.status === 401) onExpired();
      else setError(cause instanceof Error ? cause.message : "Atlas could not save the change.");
    } finally {
      if (mutation.current === controller) mutation.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = JSON.stringify([question.trim(), selected]);
    if (request.current?.key !== key) request.current = { key, id: crypto.randomUUID() };
    const requestId = request.current.id;
    void mutate(async (signal) => {
      const created = await atlasApi<Summary>(base, "POST", {
        request_id: requestId, question: question.trim(), source_ids: selected,
      }, signal);
      if (signal.aborted) return;
      request.current = null;
      setQuestion("");
      setRefresh((value) => value + 1);
      open(created.id);
    });
  }

  return <section id="research-runs" className="research-runs research-assistant"
    aria-labelledby="runs-title">
    <header className="research-heading">
      <div><h3 id="runs-title">Research Runs</h3>
        <p className="muted">Plan and compare evidence across indexed workspace sources.</p></div>
      <button type="button" className="text-link" onClick={() => {
        setError(""); setLoadError(""); setRefresh((n) => n + 1);
      }}>
        Refresh runs
      </button>
    </header>
    <form className="research-form" onSubmit={start}>
      <label htmlFor="run-question">Research question</label>
      <textarea id="run-question" value={question} required maxLength={500}
        onChange={(event) => setQuestion(event.target.value)} rows={3} />
      {indexed.length > 0 && <details>
        <summary>Choose sources{selected.length ? ` (${selected.length} selected)` : ""}</summary>
        <fieldset>
          <legend>Indexed sources</legend>
          <p className="field-help">Leave blank to search all indexed sources. Select up to eight.</p>
          {indexed.map((source) => <label key={source.id}>
            <input type="checkbox" checked={selected.includes(source.id)}
              disabled={busy || (selected.length >= 8 && !selected.includes(source.id))}
              onChange={(event) => setSelected(event.target.checked
                ? [...selected, source.id] : selected.filter((id) => id !== source.id))} />
            {source.title}
          </label>)}
          {selected.length > 0 && <button type="button" className="text-link"
            onClick={() => setSelected([])}>Clear selection</button>}
        </fieldset>
      </details>}
      {indexed.length === 0 && <p className="field-help">Index a source to start a research run.</p>}
      {!selectedAvailable && <p className="field-help">Clear the selection and choose indexed sources again.</p>}
      <button type="submit" className="button button-primary"
        disabled={busy || !question.trim() || !indexed.length || !selectedAvailable}>Start research run</button>
    </form>
    {displayedError && <p role="alert">{displayedError}</p>}
    <div className="research-layout">
      <aside className="inquiry-navigation" aria-label="Research run history">
        {history === null && <p role="status">Loading research runs…</p>}
        {history?.length === 0 && <p>No research runs yet.</p>}
        <ul>{history?.map((item) => <li key={item.id}>
          <button type="button" onClick={() => open(item.id)}
            aria-current={selectedRun === item.id ? "page" : undefined}>
            {item.question} · {labels[item.status]}
          </button>
        </li>)}</ul>
      </aside>
      {selectedRun && !detail && !displayedError && <p role="status">Loading research run…</p>}
      {detail && <article className="research-turn" aria-label="Research run detail">
        <h4>{detail.question}</h4>
        <p role="status">{labels[detail.status]}</p>
        {activeStages.includes(detail.status) && <button type="button" className="text-link"
          disabled={busy} onClick={() => void mutate(async (signal) => {
            await atlasApi(`${base}/${detail.id}/cancel`, "POST", {}, signal);
            if (!signal.aborted) setRefresh((n) => n + 1);
          })}>Cancel run</button>}
        {detail.status === "failed" && <p>{errors[detail.outcome ?? ""] ??
          "Atlas could not finish the run. Start a new run to retry."}</p>}
        {detail.stages.length > 1 && <details><summary>Run timeline</summary><ol>
          {detail.stages.map((stage, index) => <li key={index}>{labels[stage.status]}{" "}
            <time dateTime={stage.at}>{new Date(stage.at).toLocaleTimeString()}</time>
          </li>)}
        </ol></details>}
        {detail.plan.length > 0 && <><h5>Plan</h5><ol>
          {detail.plan.map((item) => <li key={item}>{item}</li>)}</ol></>}
        {detail.steps.length > 0 && <><h5>Searches</h5><ol>
          {detail.steps.map((step, index) => <li key={index}>
            <details><summary>{step.query} · {step.passages.length} excerpts</summary>
              {step.subquestion && <p>{step.subquestion}</p>}
              <p className="field-help">{step.tool} · {step.rerank_status.replaceAll("_", " ")}</p>
              <ul>{step.passages.map((excerpt) => <li key={excerpt.chunk_id}>
                <button type="button" className="text-link" onClick={(event) =>
                  onCitation({ ...excerpt, label: "" }, event.currentTarget)}>
                  {excerpt.title} · {excerpt.page_number ? `page ${excerpt.page_number}` : `excerpt ${excerpt.ordinal + 1}`}
                </button>
              </li>)}</ul>
            </details>
          </li>)}</ol></>}
        {detail.report && <>
          {detail.report.answer.length > 0 && <><h5>Answer</h5>
            <Findings claims={detail.report.answer} citations={detail.citations} onCitation={onCitation} /></>}
          {detail.report.findings.length > 0 && <><h5>Findings</h5>
            <Findings claims={detail.report.findings} citations={detail.citations} onCitation={onCitation} /></>}
          {detail.report.gaps.length > 0 && <><h5>Evidence gaps</h5><ul>
            {detail.report.gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul></>}
        </>}
      </article>}
    </div>
  </section>;
}
