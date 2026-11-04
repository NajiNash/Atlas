export interface CurrentUser {
  id: string;
  email: string;
}
export interface PersonalWorkspace {
  id: string;
  name: string;
  owner_id: string;
  role: "owner" | "member";
  created_at: string;
  updated_at: string;
}
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export async function atlasApi<T>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const multipart = body instanceof FormData;
  const timeout = AbortSignal.timeout(multipart ? 60000 : 12000);
  const response = await fetch(`/api/atlas${path}`, {
    method,
    credentials: "same-origin",
    cache: "no-store",
    headers:
      method === "GET"
        ? {}
        : multipart
          ? { "X-Atlas-CSRF": "1" }
          : { "Content-Type": "application/json", "X-Atlas-CSRF": "1" },
    body: multipart
      ? body
      : body === undefined
        ? undefined
        : JSON.stringify(body),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      data?.error?.message || "Something went wrong. Please try again.",
    );
  }
  return response.status === 204
    ? (undefined as T)
    : (response.json() as Promise<T>);
}
