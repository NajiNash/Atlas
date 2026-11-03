"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError, atlasApi, type CurrentUser } from "./atlas-api";
import { Workspace } from "./workspace";

export function AuthenticatedWorkspace() {
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    atlasApi<CurrentUser>("/auth/me")
      .then((value) => {
        if (active) setUser(value);
      })
      .catch((cause) => {
        if (!active) return;
        if (cause instanceof ApiError && cause.status === 401)
          router.replace("/login");
        else setError("Unable to check your session. Please try again.");
      });
    return () => {
      active = false;
    };
  }, [router, attempt]);
  if (!user)
    return (
      <main id="main" className="session-loading">
        <p role={error ? "alert" : "status"}>
          {error || "Checking your session…"}
        </p>
        {error && (
          <button
            className="button"
            onClick={() => {
              setError("");
              setAttempt(attempt + 1);
            }}
          >
            Try again
          </button>
        )}
      </main>
    );
  return <Workspace user={user} />;
}
