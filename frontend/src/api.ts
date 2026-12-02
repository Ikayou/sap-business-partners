import { useEffect, useState } from "react";

export const API = "/api"; // wird vom Vite-Dev-Server an das Backend weitergeleitet (vite.config.ts)

export async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API}${path}`);
  if (!res.ok) {
    // Das Backend liefert bei SAP-Fehlern eine lesbare Meldung in "detail"
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `HTTP ${res.status}`);
  }
  return res.json();
}

export function useFetch<T>(path: string) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null });
  useEffect(() => {
    let cancelled = false;
    getJson<T>(path)
      .then((data) => !cancelled && setState({ path, data }))
      .catch((e: Error) => !cancelled && setState({ path, error: e.message }));
    return () => { cancelled = true; };
  }, [path]);
  const ready = state.path === path;
  return {
    data: ready ? state.data : undefined,
    error: ready ? state.error : undefined,
    loading: !ready,
  };
}

export const fmt = (n: number) => n.toLocaleString("de-DE", { maximumFractionDigits: 0 });
export const money = (n: number, cur: string) =>
  n.toLocaleString("de-DE", { style: "currency", currency: cur });
