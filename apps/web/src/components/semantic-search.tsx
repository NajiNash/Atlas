"use client";

import { Search } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, atlasApi } from "./atlas-api";

interface Passage {
  source_id: string;
  chunk_id: string;
  title: string;
  kind: "pdf" | "url";
  text: string;
  ordinal: number;
  page_number: number | null;
  url: string | null;
  similarity: number;
}

interface SearchResults {
  items: Passage[];
  indexed_sources: number;
  incomplete_sources: number;
}

export function SemanticSearch({
  workspaceId,
  onExpired,
}: {
  workspaceId: string;
  onExpired: () => void;
}) {
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<SearchResults | null>(null);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = query.trim();
    if (!value || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    setResults(null);
    try {
      const response = await atlasApi<SearchResults>(
        `/workspaces/${workspaceId}/search`,
        "POST",
        { query: value },
        controller.signal,
      );
      if (!controller.signal.aborted) setResults(response);
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (cause instanceof ApiError && cause.status === 401) onExpired();
      else setError(cause instanceof ApiError ? cause.message : "Search could not connect. Try again.");
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <section className="semantic-search" aria-labelledby="semantic-title">
      <span className="eyebrow">04 / PASSAGE FINDER</span>
      <h3 id="semantic-title">Search by meaning</h3>
      <p className="muted" id="semantic-help">
        Find excerpts from indexed sources using a question or a phrase.
        Results are passages from your library. Ask the research desk above for a generated answer.
      </p>
      <form onSubmit={submit} className="semantic-form">
        <label htmlFor="semantic-query">Search workspace sources</label>
        <div className="semantic-field">
          <input
            id="semantic-query"
            type="search"
            aria-describedby="semantic-help"
            placeholder="What ideas connect these sources?"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            maxLength={500}
            required
          />
          <button className="button" disabled={busy || !query.trim()}>
            <Search size={16} aria-hidden="true" /> Find passages
          </button>
        </div>
      </form>
      {error && <p className="form-error" role="alert">{error}</p>}
      <p className="field-help semantic-status" role="status">
        {busy && "Searching indexed passages…"}
        {results && (
          <>
            {results.items.length
              ? `${results.items.length} ranked ${results.items.length === 1 ? "passage" : "passages"}.`
              : "No indexed passages are available in this workspace yet."}
            {results.incomplete_sources > 0 &&
              ` ${results.incomplete_sources} ${results.incomplete_sources === 1 ? "source is" : "sources are"} missing a complete index.`}
          </>
        )}
      </p>
      {results && results.items.length > 0 && (
        <>
          <p className="field-help">
            Cosine similarity ranges from −1 to 1. Higher scores indicate a closer semantic match.
          </p>
          <ol className="semantic-results" aria-label="Ranked passages">
            {results.items.map((item, index) => (
              <li key={item.chunk_id}>
                <span className="mono semantic-rank" aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <div className="semantic-passage">
                  <h4>{item.title}</h4>
                  <p className="field-help">
                    {item.kind === "pdf" ? `PDF · Page ${item.page_number ?? "unknown"}` : "Webpage"}
                    {" · "}Excerpt {item.ordinal + 1}
                    {" · "}Similarity {item.similarity.toFixed(3)}
                  </p>
                  {item.url && <p className="field-help">{item.url}</p>}
                  <blockquote>{item.text}</blockquote>
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}
