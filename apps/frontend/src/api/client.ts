const configuredApiBase = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");

function resolveApiBase() {
  if (typeof window === "undefined") {
    return configuredApiBase;
  }
  const host = window.location.hostname;
  const isLocalHost = host === "localhost" || host === "127.0.0.1" || host === "0.0.0.0";
  const configuredIsLocal = /^https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?$/i.test(configuredApiBase);
  if (configuredIsLocal && !isLocalHost) {
    return "";
  }
  return configuredApiBase;
}

const API_BASE = resolveApiBase();

export const apiBase = API_BASE;

/**
 * Build a URL for a stored asset. The raw /storage StaticFiles mount was
 * removed in v1.0 — assets now live behind /api/storage/<path> which
 * authenticates via the admin session cookie (set on login) for the admin
 * dashboard, or via signed ?exp&sig params for public report viewers.
 */
export function storageUrl(path?: string | null) {
  if (!path) return "";
  if (/^https?:\/\//.test(path) || path.startsWith("data:")) return path;
  return `${API_BASE}/api/storage/${path.replace(/^\/+/, "")}`;
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = localStorage.getItem("bella_admin_token");
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const response = await fetch(`${API_BASE}${path}`, {
    credentials: "include", // also send admin session cookie for /api/storage img tags
    ...options,
    headers,
  });
  if (!response.ok) {
    if (response.status === 401) {
      localStorage.removeItem("bella_admin_token");
    }
    const error = await response.json().catch(() => ({ detail: "Ошибка запроса" }));
    throw new Error(error.detail || "Ошибка запроса");
  }
  return response.json() as Promise<T>;
}
