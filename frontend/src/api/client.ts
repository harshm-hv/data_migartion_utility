const viteEnv = (import.meta as ImportMeta & { env?: { VITE_API_BASE_URL?: string } }).env;
const API_BASE_URL = (viteEnv?.VITE_API_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const REQUEST_TIMEOUT_MS = 30_000;

export class ApiError extends Error {
  readonly status: number;
  readonly details: unknown;

  constructor(message: string, status: number, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

type QueryParams = Record<string, string | number | boolean | null | undefined>;

function errorMessage(status: number, details: unknown): string {
  if (typeof details === "string" && details) return details;
  if (details && typeof details === "object") {
    const body = details as { detail?: unknown; message?: unknown };
    const candidate = body.detail ?? body.message;
    if (typeof candidate === "string") return candidate;
    if (Array.isArray(candidate)) {
      const messages = candidate.map((item: unknown) => {
        if (!item || typeof item !== "object") return String(item);
        const issue = item as { loc?: unknown; msg?: unknown };
        const location = Array.isArray(issue.loc) ? issue.loc.filter((part): part is string | number => typeof part === "string" || typeof part === "number").filter(part => part !== "body").join(" → ") : "";
        const message = typeof issue.msg === "string" ? issue.msg : "Invalid value";
        return location ? `${location}: ${message}` : message;
      }).filter(Boolean);
      if (messages.length) return messages.join("; ");
    }
    if (candidate !== undefined) return `Request failed (${status}): ${JSON.stringify(candidate)}`;
  }
  if (status === 422) return "The submitted data is invalid. Check the fields and try again.";
  if (status === 502 || status === 400) return "The request could not be completed by the backend or Odoo.";
  return `Request failed with status ${status}.`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const controller = new AbortController();
  const timeoutId = globalThis.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`, {
      ...init,
      signal: controller.signal,
    });
    if (!response.ok) {
      let details: unknown;
      try { details = await response.json(); } catch { details = await response.text().catch(() => undefined); }
      throw new ApiError(errorMessage(response.status, details), response.status, details);
    }
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof Error && error.name === "AbortError") {
      throw new ApiError("The request timed out. Please try again.", 0, error);
    }
    throw new ApiError(error instanceof Error ? `Network error: ${error.message}` : "A network error occurred.", 0, error);
  } finally {
    globalThis.clearTimeout(timeoutId);
  }
}

export function apiGet<T>(path: string, params?: QueryParams): Promise<T> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== null && value !== undefined) query.set(key, String(value));
  }
  const queryString = query.toString();
  const suffix = queryString ? `?${queryString}` : "";
  return request<T>(`${path}${suffix}`, { method: "GET" });
}

export function apiPostJson<T, B = unknown>(path: string, body?: B): Promise<T> {
  return request<T>(path, { method: "POST", ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
}

export function apiPutJson<T, B = unknown>(path: string, body: B): Promise<T> {
  return request<T>(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

export function apiPostFormData<T>(path: string, formData: FormData): Promise<T> {
  return request<T>(path, { method: "POST", body: formData });
}

export async function apiDownloadBlob(path: string, defaultFilename: string, onText?: (text: string) => void): Promise<void> {
  const controller = new AbortController();
  const timeoutId = globalThis.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`, { signal: controller.signal });
    if (!response.ok) {
      let details: unknown;
      try { details = await response.json(); } catch { details = await response.text().catch(() => undefined); }
      throw new ApiError(errorMessage(response.status, details), response.status, details);
    }
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
    const plain = disposition.match(/filename="?([^";]+)"?/i)?.[1];
    let filename = defaultFilename;
    try { if (encoded) filename = decodeURIComponent(encoded); else if (plain) filename = plain; } catch { filename = plain ?? defaultFilename; }
    const blob = await response.blob();
    if (onText) onText(await blob.text());
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof Error && error.name === "AbortError") throw new ApiError("The download timed out. Please try again.", 0, error);
    throw new ApiError(error instanceof Error ? `Network error: ${error.message}` : "A network error occurred.", 0, error);
  } finally { globalThis.clearTimeout(timeoutId); }
}
