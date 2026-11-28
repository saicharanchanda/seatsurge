// Thin fetch wrapper for the SeatSurge APIs behind Traefik (/api/<service>).
//
// Auth is a cookie session (HttpOnly `sid`, set by /api/auth/login). State-changing requests also send
// the CSRF token from the login (or /me) response. It lives in memory only (never localStorage), and
// AuthProvider re-fetches it via /me after a page reload.

export interface ErrorDetail {
  field: string | null;
  message: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetail[];
  readonly requestId: string | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: ErrorDetail[] = [],
    requestId: string | null = null,
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

let csrfToken: string | null = null;
export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

type Method = "GET" | "POST" | "PATCH" | "DELETE";
interface Options {
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export async function api<T>(method: Method, path: string, options: Options = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError(0, "network_error", "Can't reach SeatSurge. Check your connection and try again.");
  }
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  const data: unknown = text ? safeJson(text) : null;
  if (!response.ok) throw toApiError(response, data);
  return data as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

export function toApiError(response: Pick<Response, "status" | "headers">, data: unknown): ApiError {
  const error = (
    data as { error?: { code?: string; message?: string; details?: ErrorDetail[]; request_id?: string } }
  )?.error;
  if (error?.code) {
    return new ApiError(
      response.status,
      error.code,
      error.message ?? "Something went wrong",
      error.details ?? [],
      error.request_id ?? response.headers.get("x-request-id"),
    );
  }
  const fallback =
    response.status === 429 ? "Too many requests. Please wait a moment." : "Something went wrong";
  return new ApiError(response.status, response.status === 429 ? "rate_limited" : "http_error", fallback);
}

/** Human-friendly message for an error thrown by `api`, with field details when there are any. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "validation_error" && err.details.length) {
      return err.details
        .map((d) => (d.field ? `${d.field.replace(/^body\./, "")}: ${d.message}` : d.message))
        .join("; ");
    }
    return err.message;
  }
  return "Something went wrong";
}
