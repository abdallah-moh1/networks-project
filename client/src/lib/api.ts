// HTTP helper: adds the access token, retries once after a 401 using a
// single shared refresh (single-flight lock), and times every request.
import { clearSession, getAccessToken, getRefreshToken, setAccessToken } from "./storage";

type MetricHook = (name: string, value: number) => void;
let logMetric: MetricHook = () => {};
export const setApiMetricHook = (hook: MetricHook) => {
  logMetric = hook;
};

const JSON_HEADERS = { "Content-Type": "application/json" };
const isAuthUrl = (url: string) => /^\/api\/auth(?:\/|$)/.test(url);

async function timedFetch(url: string, options?: RequestInit): Promise<Response> {
  const start = performance.now();
  try {
    return await fetch(url, options);
  } finally {
    logMetric("http_rtt_ms", performance.now() - start);
  }
}

let refreshPromise: Promise<string> | null = null;

// Simultaneous 401s and WebSocket token_expired errors all await ONE refresh.
export function refreshAccessToken(): Promise<string> {
  refreshPromise ??= (async () => {
    const refreshToken = getRefreshToken();
    if (!refreshToken) {
      clearSession();
      throw new Error("No refresh token");
    }
    const res = await timedFetch("/api/auth/refresh", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (getRefreshToken() !== refreshToken) throw new Error("Session changed");
    if (!res.ok) {
      if (res.status === 401) clearSession();
      throw new Error("Token refresh failed");
    }
    const { access_token } = (await res.json()) as { access_token: string };
    setAccessToken(access_token);
    return access_token;
  })().finally(() => {
    refreshPromise = null;
  });
  return refreshPromise;
}

export async function apiFetch(url: string, options: RequestInit = {}): Promise<Response> {
  const headers = new Headers(options.headers);
  const token = getAccessToken();
  const session = getRefreshToken();
  if (token && !isAuthUrl(url)) headers.set("Authorization", `Bearer ${token}`);

  const res = await timedFetch(url, { ...options, headers });
  if (res.status !== 401 || isAuthUrl(url)) return res;
  if (getRefreshToken() !== session) throw new Error("Session changed");

  try {
    const current = getAccessToken();
    const fresh = current && current !== token ? current : await refreshAccessToken();
    if (getRefreshToken() !== session) throw new Error("Session changed");
    headers.set("Authorization", `Bearer ${fresh}`);
    return await timedFetch(url, { ...options, headers });
  } catch (error) {
    if (!getRefreshToken()) window.location.replace("/login");
    throw error;
  }
}

export const postJson = (url: string, body: unknown) =>
  apiFetch(url, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
