/**
 * The API client.
 *
 * Identity is a session token from a sign-in and nothing else. The client
 * never states a name or a role; the server looks both up from the token.
 */

export type Role = "analyst" | "reviewer" | "approver" | "admin";

export interface User {
  username: string;
  name: string;
  role: Role;
}

const BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");
const KEY = "prospect.session";

let token = sessionStorage.getItem(KEY) ?? "";
let onExpired: () => void = () => undefined;

/** Called when the server no longer accepts the session. */
export function whenExpired(handler: () => void) {
  onExpired = handler;
}

function keep(next: string) {
  token = next;
  if (next) sessionStorage.setItem(KEY, next);
  else sessionStorage.removeItem(KEY);
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail?: unknown,
  ) {
    super(message);
  }
}

function explain(body: unknown, status: number): string {
  if (typeof body === "string") return body || `the request failed (${status})`;
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) =>
        `${(d.loc ?? []).slice(1).join(".")}: ${d.msg ?? ""}`,
      )
      .join("; ");
  const error = (detail as { error?: unknown } | undefined)?.error;
  return typeof error === "string" ? error : `the request failed (${status})`;
}

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (typeof init.body === "string") headers["Content-Type"] = "application/json";
  const response = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!response.ok) {
    const text = await response.text();
    let body: unknown = text;
    try {
      body = JSON.parse(text);
    } catch {
      /* not JSON; keep the text */
    }
    if (response.status === 401 && token) {
      keep("");
      onExpired();
    }
    throw new ApiError(response.status, explain(body, response.status), body);
  }
  return response;
}

async function json<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await call(path, {
    method,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  get: <T>(path: string) => json<T>(path),
  post: <T>(path: string, body?: unknown) => json<T>(path, "POST", body),
  put: <T>(path: string, body?: unknown) => json<T>(path, "PUT", body),
  upload: async <T>(path: string, form: FormData) =>
    (await (await call(path, { method: "POST", body: form })).json()) as T,
  blob: async (path: string) => (await call(path)).blob(),
};

/** Fetch a file with the session attached, then hand it to the browser. */
export async function saveFile(path: string, fallback: string) {
  const response = await call(path);
  const name =
    response.headers.get("content-disposition")?.match(/filename="?([^";]+)"?/)?.[1] ??
    fallback;
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  URL.revokeObjectURL(url);
}

export async function signIn(username: string, password: string): Promise<User> {
  const body = await json<{ token: string; user: User }>("/api/auth/login", "POST", {
    username,
    password,
  });
  keep(body.token);
  return body.user;
}

/** Enter as a role, where the installation allows it. No password. */
export async function chooseRole(role: Role): Promise<User> {
  const body = await json<{ token: string; user: User }>("/api/auth/choose",
    "POST", { role });
  keep(body.token);
  return body.user;
}

export async function signOut() {
  try {
    await json("/api/auth/logout", "POST");
  } finally {
    keep("");
  }
}

/** The signed-in person, or null when there is no live session. */
export async function whoAmI(): Promise<User | null> {
  if (!token) return null;
  try {
    return await json<User>("/api/auth/me");
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) return null;
    throw cause;
  }
}

/** The page image for a citation, with the cited cell boxed on it. */
export function pageImagePath(
  documentId: number,
  page: number,
  bbox?: { x0: number; y0: number; x1: number; y1: number } | null,
): string {
  const params = new URLSearchParams({ printed: "true" });
  if (bbox)
    (["x0", "y0", "x1", "y1"] as const).forEach((k) => params.set(k, String(bbox[k])));
  return `/api/documents/${documentId}/pages/${page}.png?${params}`;
}
