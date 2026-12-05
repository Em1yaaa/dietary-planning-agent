export const API_BASE = (
  import.meta.env.VITE_API_BASE_URL || window.location.origin
).replace(/\/$/, "");

const SESSION_KEY = "fotile-product-session";

export type Account = {
  id: string;
  username: string;
  role: "USER" | "ADMIN";
  profile_id: string | null;
  status: string;
};

export type Session = { access_token: string; token_type: string; user: Account };

export function getSession(): Session | null {
  try {
    const value = localStorage.getItem(SESSION_KEY);
    return value ? (JSON.parse(value) as Session) : null;
  } catch {
    localStorage.removeItem(SESSION_KEY);
    return null;
  }
}

export function saveSession(session: Session): void {
  localStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  localStorage.removeItem(SESSION_KEY);
}

export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const session = getSession();
  const headers = new Headers(options.headers);
  if (session?.access_token) headers.set("Authorization", `Bearer ${session.access_token}`);
  if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const response = await fetch(API_BASE + path, { ...options, headers });
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/v1/auth/login") clearSession();
    const detail = typeof data === "object" && data ? data.detail : data;
    throw new Error(String(detail || `请求失败 ${response.status}`));
  }
  return data as T;
}

export async function login(username: string, password: string): Promise<Session> {
  const session = await api<Session>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  saveSession(session);
  return session;
}

export async function logout(): Promise<void> {
  try {
    await api("/api/v1/auth/logout", { method: "POST" });
  } finally {
    clearSession();
  }
}
