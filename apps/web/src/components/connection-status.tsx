"use client";
import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
type State = "checking" | "ready" | "unavailable";
export function ConnectionStatus() {
  const [state, setState] = useState<State>("checking");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 6000);
    const base = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
    fetch(`${base.replace(/\/$/, "")}/ready`, {
      signal: controller.signal,
      cache: "no-store",
    })
      .then(async (response) => {
        const body = await response.json();
        if (
          !response.ok ||
          body.status !== "ready" ||
          body.database !== "connected"
        )
          throw new Error("Not ready");
        setState("ready");
      })
      .catch(() => {
        setState("unavailable");
      })
      .finally(() => clearTimeout(timeout));
    return () => {
      controller.abort();
      clearTimeout(timeout);
    };
  }, [attempt]);
  return (
    <div className={`connection connection-${state}`}>
      <div role="status" aria-live="polite">
        <span className="status-dot" />
        <span>
          {state === "checking"
            ? "Checking connection"
            : state === "ready"
              ? "All systems connected"
              : "Backend unavailable"}
        </span>
      </div>
      <p>
        {state === "ready"
          ? "API + PostgreSQL · last check passed"
          : state === "checking"
            ? "Contacting API + PostgreSQL"
            : "Start the local services, then retry."}
      </p>
      <button
        className="text-link"
        onClick={() => {
          setState("checking");
          setAttempt((n) => n + 1);
        }}
        disabled={state === "checking"}
      >
        <RefreshCw size={12} /> Check connection
      </button>
    </div>
  );
}
