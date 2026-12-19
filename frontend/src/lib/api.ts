/**
 * The API client.
 *
 * Every call carries the caller's role, because the server enforces access by
 * classification and a screen that forgot to send one would quietly be
 * treated as the least privileged.
 */

export type Role = "analyst" | "reviewer" | "admin";

const BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

export interface Identity {
  role: Role;
  name: string;
}

let identity: Identity = {
  role: (localStorage.getItem("prospect.role") as Role) || "reviewer",
  name: localStorage.getItem("prospect.user") || "Reviewer",
};

export function getIdentity(): Identity {
  return identity;
}

export function setIdentity(next: Identity) {
  identity = next;
  localStorage.setItem("prospect.role", next.role);
  localStorage.setItem("prospect.user", next.name);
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

function headers(extra: Record<string, string> = {}) {
  return {
    "X-Prospect-Role": identity.role,
    "X-Prospect-User": identity.name,
    ...extra,
  };
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: headers(
      init.body ? { "Content-Type": "application/json" } : {},
    ),
  });
  if (!response.ok) {
    let detail: unknown = await response.text();
    try {
      detail = JSON.parse(detail as string);
    } catch {
      /* the body was not JSON; keep the text */
    }
    const message =
      typeof detail === "object" && detail !== null && "detail" in detail
        ? typeof (detail as { detail: unknown }).detail === "string"
          ? ((detail as { detail: string }).detail)
          : JSON.stringify((detail as { detail: unknown }).detail)
        : String(detail);
    throw new ApiError(response.status, message, detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
};

/** The page image for a citation, with the quoted sentence boxed on it. */
export function pageImageUrl(
  documentId: number,
  page: number,
  bbox?: { x0: number; y0: number; x1: number; y1: number } | null,
): string {
  const params = new URLSearchParams({ printed: "true" });
  if (bbox) {
    params.set("x0", String(bbox.x0));
    params.set("y0", String(bbox.y0));
    params.set("x1", String(bbox.x1));
    params.set("y1", String(bbox.y1));
  }
  return `${BASE}/api/documents/${documentId}/pages/${page}.png?${params}`;
}

export function downloadUrl(outputId: number): string {
  return `${BASE}/api/outputs/${outputId}/download`;
}
