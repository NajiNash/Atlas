"use client";
import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight } from "lucide-react";
import { Brand } from "./brand";
import { atlasApi } from "./atlas-api";

export function AuthForm({
  mode,
  sessionExpired = false,
}: {
  mode: "login" | "register";
  sessionExpired?: boolean;
}) {
  const router = useRouter();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const registration = mode === "register";
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password"));
    setError("");
    if (registration && (password.length < 15 || new Set(password).size < 5)) {
      setError("Use 15–128 characters with at least five distinct characters.");
      return;
    }
    setBusy(true);
    try {
      await atlasApi(`/auth/${mode}`, "POST", {
        email: form.get("email"),
        password,
      });
      router.replace("/workspace");
      router.refresh();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Unable to connect. Please try again.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <main id="main" className="auth-page">
      <header>
        <Brand />
        <Link className="text-link" href="/">
          Back to Atlas
        </Link>
      </header>
      <div className="auth-layout">
        <section className="auth-intro">
          <span className="eyebrow">ATLAS / YOUR FIELD OF DISCOVERY</span>
          <h1>
            {registration ? (
              <>
                A place for
                <br />
                your <em>perspective.</em>
              </>
            ) : (
              <>
                Return to
                <br />
                your <em>perspective.</em>
              </>
            )}
          </h1>
          <p>
            Your questions deserve a place to grow. Create personal workspaces
            and pick up where you left off.
          </p>
          <span className="mono muted">02 / KNOWLEDGE IN CONTEXT</span>
        </section>
        <section className="auth-card" aria-labelledby="auth-title">
          <span className="eyebrow">
            {registration ? "BEGIN YOUR ATLAS" : "WELCOME BACK"}
          </span>
          <h2 id="auth-title">
            {registration ? "Create an account" : "Log in"}
          </h2>
          {sessionExpired && (
            <p role="status" className="field-help">
              Your session has expired. Log in again to continue.
            </p>
          )}
          <form onSubmit={submit} aria-busy={busy}>
            <label htmlFor="email">Email address</label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              required
              maxLength={254}
              disabled={busy}
            />
            <label htmlFor="password">Password</label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete={registration ? "new-password" : "current-password"}
              required
              minLength={registration ? 15 : 1}
              maxLength={128}
              disabled={busy}
              aria-describedby={registration ? "password-help" : undefined}
            />
            {registration && (
              <p id="password-help" className="field-help">
                Use 15–128 characters with at least five distinct characters. A
                long, unique passphrase works well.
              </p>
            )}
            {error && (
              <p role="alert" className="form-error">
                {error}
              </p>
            )}
            <button className="button" disabled={busy} type="submit">
              {busy
                ? "Please wait…"
                : registration
                  ? "Create account"
                  : "Log in"}
              <ArrowRight size={16} />
            </button>
          </form>
          <p className="auth-switch">
            {registration ? "Already have an account?" : "New to Atlas?"}{" "}
            <Link href={registration ? "/login" : "/register"}>
              {registration ? "Log in" : "Create an account"}
            </Link>
          </p>
          <p className="field-help">
            Collect PDFs and public webpages in your workspace. AI research
            tools are still in development.
          </p>
        </section>
      </div>
    </main>
  );
}
