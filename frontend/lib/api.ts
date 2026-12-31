"use client";
import { useCallback, useEffect, useMemo, useState } from "react";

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
export const get = (p: string, ms = 20000) => fetch(p, { credentials: "same-origin", signal: AbortSignal.timeout(ms) }).then(read);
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
/** Asks for the bot's state every second. Plain requests get through antivirus scanners and proxies that hold back streams. */
export function useLive(on: boolean) {
  const [state, setState] = useState<Any>(null);
  const [conn, setConn] = useState<Conn>("connecting");
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!on) return;
    let t: ReturnType<typeof setTimeout>, dead = false, bad = 0, app = "";
    const tick = async () => {
      try {
        const s = await get("/api/state", 8000); if (dead) return;
        if (app && s.app && s.app !== app) { location.reload(); return; }
        app = s.app || app; bad = 0; setState(s); setConn("live"); setNote("");
      } catch (e: Any) { if (dead) return; bad++; if (bad > 1) setConn("lost"); setNote(e instanceof ApiError ? e.message : (["localhost", "127.0.0.1"].includes(location.hostname) ? "The bot is not running, or its window was closed" : "This phone cannot reach the bot. It may be off, or the private connection may be switched off on this device")); }
      t = setTimeout(tick, bad ? Math.min(1000 * bad, 5000) : 1000);
    };
    const wake = () => { if (!document.hidden) { clearTimeout(t); tick(); } };
    tick(); document.addEventListener("visibilitychange", wake);
    return () => { dead = true; clearTimeout(t); document.removeEventListener("visibilitychange", wake); };
  }, [on]);
  const log = useMemo<Any[]>(() => (state ? state.log.slice().reverse() : []), [state]);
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
