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
  let response: Response;
  try {
    response = await fetch(API_BASE + path, { cache: "no-store", ...options, headers });
  } catch (reason) {
    if (options.signal?.aborted) throw reason;
    throw new Error("暂时无法连接服务，请检查网络后重试。");
  }
  if (response.status === 204 || response.status === 205) return undefined as T;
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/v1/auth/login" && session?.access_token && session.access_token === getSession()?.access_token) {
      clearSession();
      window.dispatchEvent(new Event("dietary-session-expired"));
    }
    const detail = typeof data === "object" && data ? data.detail : data;
    const fallback = `请求失败（${response.status}），请稍后重试。`;
    if (Array.isArray(detail)) {
      const messages = detail.map(item => typeof item?.msg === "string" ? item.msg : "").filter(Boolean);
      throw new Error(messages.join("，") || "请检查填写内容后重试。");
    }
    throw new Error(typeof detail === "string" && detail.trim() && !contentType.includes("text/html") ? detail : fallback);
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

let activePlanningTurns = 0;
export const isPlanning = () => activePlanningTurns > 0;
export function observePlanning(listener: () => void) {
  window.addEventListener("dietary-planning-activity", listener);
  return () => window.removeEventListener("dietary-planning-activity", listener);
}
export async function planningTurn<T = any>(path: string, options: RequestInit): Promise<T> {
  activePlanningTurns++;
  window.dispatchEvent(new Event("dietary-planning-activity"));
  try {
    return await api<T>(path, options);
  } finally {
    activePlanningTurns--;
    window.dispatchEvent(new Event("dietary-planning-activity"));
  }
}

export async function logout(): Promise<void> {
  try {
    await api("/api/v1/auth/logout", { method: "POST" });
  } finally {
    clearSession();
  }
}
