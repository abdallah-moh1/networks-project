import {
  getAccessToken,
  getRefreshToken,
  setAccessToken,
  clearSession,
} from "./storage";

let refreshPromise: Promise<string> | null = null;

type MetricHook = (
  name: string,
  value: number
) => void;

let logMetric: MetricHook = () => {};

export function setApiMetricHook(
  hook: MetricHook
): void {
  logMetric = hook;
}

async function measuredFetch(
  url: string,
  options: RequestInit = {}
): Promise<Response> {
  const start = performance.now();

  try {
    return await fetch(url, options);
  } finally {
    logMetric("http_rtt_ms", performance.now() - start);
  }
}

export async function refreshAccessToken(): Promise<string> {
  if (refreshPromise) {
    return refreshPromise;
  }

  const refreshToken = getRefreshToken();

  if (!refreshToken) {
    clearSession();
    throw new Error("No refresh token");
  }

  refreshPromise = (async () => {
    const response = await measuredFetch(
      "/api/auth/refresh",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          refresh_token: refreshToken,
        }),
      }
    );

    if (!response.ok) {
      if (response.status === 401 &&
          getRefreshToken() === refreshToken) {
        clearSession();
      }

      throw new Error("Token refresh failed");
    }

    const data = await response.json();

    if (getRefreshToken() !== refreshToken) {
      throw new Error("Session changed");
    }

    setAccessToken(data.access_token);

    return data.access_token;
  })();

  try {
    return await refreshPromise;
  } finally {
    refreshPromise = null;
  }
}

export async function apiFetch(
  url: string,
  options: RequestInit = {}
): Promise<Response> {
  const headers = new Headers(options.headers);

  const isAuthEndpoint = /^\/api\/auth(?:\/|$)/.test(url);

  const accessToken = getAccessToken();
  const sessionToken = getRefreshToken();

  if (accessToken && !isAuthEndpoint) {
    headers.set(
      "Authorization",
      `Bearer ${accessToken}`
    );
  }

  const response = await measuredFetch(url, {
    ...options,
    headers,
  });

  if (response.status !== 401 || isAuthEndpoint) {
    return response;
  }

  if (getRefreshToken() !== sessionToken) {
    throw new Error("Session changed");
  }

  try {
    const currentToken = getAccessToken();

    const newToken =
      currentToken && currentToken !== accessToken
        ? currentToken
        : await refreshAccessToken();

    if (getRefreshToken() !== sessionToken) {
      throw new Error("Session changed");
    }

    headers.set(
      "Authorization",
      `Bearer ${newToken}`
    );

    return await measuredFetch(url, {
      ...options,
      headers,
    });
  } catch (error) {
    if (!getRefreshToken()) {
      window.location.replace("/login");
    }

    throw error;
  }
}