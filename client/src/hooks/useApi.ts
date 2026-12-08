// Load JSON from an authenticated endpoint with loading / error / reload state.
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../lib/api";

export function useApi<T>(url: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    apiFetch(url, { signal: ctrl.signal })
      .then(async (res) => {
        if (!res.ok) {
          throw new Error(
            res.status === 401 ? "Your session has expired. Please sign in again." : `Request failed (HTTP ${res.status}).`,
          );
        }
        const json = (await res.json()) as T;
        if (ctrl.signal.aborted) return;
        setData(json);
        setError(null);
      })
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "Something went wrong.");
      });
    return () => ctrl.abort();
  }, [url, version]);

  const reload = useCallback(() => {
    setError(null);
    setVersion((v) => v + 1);
  }, []);

  return { data, setData, error, loading: data === null && error === null, reload };
}
