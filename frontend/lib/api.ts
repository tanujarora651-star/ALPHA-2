"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = any;
export class ApiError extends Error { constructor(public status: number, m: string) { super(m); } }

async function read(r: Response) {
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401 && !r.url.endsWith("/api/login")) window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(r.status, typeof j.detail === "string" ? j.detail : `Request failed (${r.status})`);
  }
  return j;
}
export const get = (p: string) => fetch(p, { credentials: "same-origin" }).then(read);
export const post = (p: string, b: object = {}) =>
  fetch(p, { method: "POST", credentials: "same-origin", headers: { "content-type": "application/json", "x-alpha2": "1" }, body: JSON.stringify(b) }).then(read);

/** Polls an endpoint. Keeps the last good answer and reports the error beside it. */
export function useApi(path: string | null, every = 0) {
  const [s, set] = useState<{ d: Any; e: string; p: string | null }>({ d: null, e: "", p: null });
  const load = useCallback(() => { if (path) get(path).then((d) => set({ d, e: "", p: path }), (e) => set((o) => ({ ...o, e: e.message }))); }, [path]);
  useEffect(() => { load(); if (!every) return; const t = setInterval(() => document.hidden || load(), every); return () => clearInterval(t); }, [load, every]);
  return { data: s.p === path ? s.d : null, error: s.e, reload: load };
}

export type Conn = "connecting" | "live" | "lost";
export function useLive(on: boolean) {
  const [state, setState] = useState<Any>(null);
  const [log, setLog] = useState<Any[]>([]);
  const [conn, setConn] = useState<Conn>("connecting");
  const [note, setNote] = useState("");
  const seen = useRef(false);
  useEffect(() => {
    if (!on) return;
    let es: EventSource | null = null, t: ReturnType<typeof setTimeout>, wait = 1000, dead = false, last = Date.now();
    const again = () => { es?.close(); if (dead) return; setConn("lost"); get("/api/state").then(() => setNote(""), (e) => setNote(e.message)); clearTimeout(t); t = setTimeout(open, wait); wait = Math.min(wait * 2, 15000); };
    const open = () => {
      es = new EventSource("/api/stream");
      es.addEventListener("state", (m) => {
        const s = JSON.parse((m as MessageEvent).data); last = Date.now(); wait = 1000; setConn("live"); setNote(""); setState(s);
        if (!seen.current) { seen.current = true; setLog(s.log.slice().reverse()); }
      });
      es.addEventListener("log", (m) => setLog((l) => [JSON.parse((m as MessageEvent).data), ...l].slice(0, 200)));
      es.onerror = again;
    };
    open();
    const w = setInterval(() => { if (Date.now() - last > 12000) { last = Date.now(); again(); } }, 4000);
    return () => { dead = true; es?.close(); clearTimeout(t); clearInterval(w); };
  }, [on]);
  return { state, setState, log, conn, note };
}

export const usd = (v: Any, d = 2) => v == null ? "n/a" : (v < 0 ? "−" : "") + "$" + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
export const signed = (v: Any, d = 2, unit = "") => v == null ? "n/a" : (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) + unit;
export const px = (v: Any) => v == null ? "n/a" : v.toLocaleString("en-US", { minimumFractionDigits: v < 1000 ? 2 : 1, maximumFractionDigits: v < 1000 ? 2 : 1 });
export const pct = (v: Any, d = 1) => v == null ? "n/a" : (v < 0 ? "−" : "") + Math.abs(v * 100).toFixed(d) + "%";
export const time = (t: number) => new Date(t).toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });
const TERMS: Record<string, string> = { fvg: "FVG", bos: "BOS", choch: "CHoCH", vwap: "VWAP", cvd: "CVD", oi: "open-interest", ts: "time-series", orb: "opening range", lightgbm: "LightGBM", kalman: "Kalman", donchian: "Donchian", bollinger: "Bollinger" };
export const words = (s: string) => (s || "").split("_").map((w) => TERMS[w] || w).join(" ").replace(/^./, (c) => c.toUpperCase());
export const coin = (s: string) => s.replace("USDT", "");
