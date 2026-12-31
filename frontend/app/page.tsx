"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, BrainCircuit, CandlestickChart, Crosshair, FlaskConical, Gauge, Layers, LineChart, Network as Net, Radar, Settings as Cog, ShieldCheck, Telescope, Wallet } from "lucide-react";
import { Any, get, post, time, useLive, words } from "@/lib/api";
import { Btn, Tag } from "@/components/ui";
import { Bot, Command, Engines, Liquidity, Network, Oracle, Performance, Positions, Risk, Settings, Strategies } from "@/components/screens";
import { Charts } from "@/components/chart";
import { Signals } from "@/components/signals";

const NAV: [string, string, Any, Any][] = [
  ["command", "Command", Gauge, Command], ["signals", "Signals", Crosshair, Signals], ["charts", "Charts", CandlestickChart, Charts], ["positions", "Positions", Wallet, Positions],
  ["bot", "Bot", Activity, Bot],  ["engines", "Analysts", BrainCircuit, Engines], ["oracle", "Forecasts", Telescope, Oracle], ["liquidity", "Liquidity", Radar, Liquidity], ["strategies", "Strategies", FlaskConical, Strategies],
  ["performance", "Performance", LineChart, Performance], ["risk", "Risk", ShieldCheck, Risk], ["network", "Data", Net, Network], ["settings", "Settings", Cog, Settings]];
const MAIN = NAV.slice(0, 4), MORE = NAV.slice(4);

function Login({ ok }: { ok: () => void }) {
  const [pw, set] = useState(""), [e, setE] = useState(""), [busy, setBusy] = useState(false);
  return <main className="grid min-h-dvh place-items-center p-4"><form className="panel w-full max-w-sm space-y-4 p-6" onSubmit={(x) => { x.preventDefault(); setBusy(true); post("/api/login", { password: pw }).then(ok, (r) => setE(r.message)).finally(() => setBusy(false)); }}>
    <h1 className="text-[24px] font-semibold tracking-tight">ALPHA 2</h1><label className="block text-[14px] text-dim">Password<input type="password" autoComplete="current-password" autoFocus value={pw} onChange={(x) => set(x.target.value)} className="mt-1 h-12 w-full rounded-lg border border-line bg-void px-3 text-[16px] text-ink" /></label>
    {e && <p role="alert" className="text-[14px] text-dn">{e}</p>}<Btn type="submit" kind="primary" disabled={busy || !pw}>Sign in</Btn></form></main>;
}

export default function App() {
  const [auth, setAuth] = useState<boolean | null>(null), [tab, setTab] = useState("command"), [symbol, setSymbol] = useState("BTCUSDT");
  const { state, setState, log, conn, note } = useLive(auth === true);
  const go = useCallback((t: string) => { location.hash = t; }, []);
  useEffect(() => {
    get("/api/state").then(() => setAuth(true), (e) => setAuth(e.status !== 401));
    const h = () => { const k = location.hash.slice(1); setTab(NAV.some((n) => n[0] === k) ? k : "command"); window.scrollTo(0, 0); }, out = () => setAuth(false);
    h(); window.addEventListener("hashchange", h); window.addEventListener("signed-out", out);
    if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
    return () => { window.removeEventListener("hashchange", h); window.removeEventListener("signed-out", out); };
  }, []);
  const told = useRef(0);
  useEffect(() => {
    const e = log[0]; if (!e || e.wall <= told.current) return;
    const first = told.current === 0; told.current = e.wall;
    if (!first && typeof Notification !== "undefined" && Notification.permission === "granted" && (e.kind === "incident" || e.kind === "executing" || e.kind === "learning" || (e.kind === "control" && e.text.startsWith("EMERGENCY")))) new Notification("ALPHA 2", { body: e.text, icon: "/icon-192.png" });
  }, [log]);
  if (auth === null) return null;
  if (!auth) return <Login ok={() => setAuth(true)} />;
  const item = NAV.find((n) => n[0] === tab)!, Screen = item[3], inMore = MORE.some((n) => n[0] === tab);
  return <div className="mx-auto flex max-w-[1400px]">
    <nav aria-label="Sections" className="sticky top-0 hidden h-dvh w-52 shrink-0 flex-col gap-0.5 border-r border-line p-3 lg:flex"><div className="px-3 pt-2 pb-5 text-[19px] font-semibold tracking-tight">ALPHA 2</div>
      {NAV.map(([k, t, I]) => <a key={k} href={`#${k}`} aria-current={k === tab ? "page" : undefined} className={`flex min-h-10 items-center gap-3 rounded-lg px-3 text-[14px] font-medium ${k === tab ? "bg-raise text-ink" : "text-dim hover:text-ink"}`}><I size={17} className={k === tab ? "text-cy" : ""} />{t}</a>)}</nav>
    <div className="min-w-0 flex-1">
      <header className="sticky top-0 z-30 border-b border-line bg-void/90 px-3 pt-[env(safe-area-inset-top)] backdrop-blur sm:px-5"><div className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 py-2"><h1 className="text-[17px] font-semibold">{item[1]}</h1>
        {state && <><Tag kind={state.killed ? "bad" : "cy"}>{state.killed ? "Emergency stop" : words(state.mode.toLowerCase())}</Tag>{state.feed.kind === "replay" ? <Tag kind="warn">Replay of {time(state.now)}</Tag> : <span className="hidden text-[13px] text-dim sm:inline">{state.feed.name}</span>}</>}
        <span className={`ml-auto flex items-center gap-1.5 text-[13px] ${conn === "live" ? "text-dim" : "text-warn"}`}><i className={`size-2 rounded-full ${conn === "live" ? "bg-up" : "bg-warn"}`} /><span className={conn === "live" ? "sr-only sm:not-sr-only" : ""}>{conn === "live" ? "Connected" : conn === "lost" ? "Reconnecting" : "Connecting"}</span></span></div>
        {inMore && <div className="scrollx -mx-3 flex gap-1 px-3 pb-2 lg:hidden">{MORE.map(([k, t]) => <a key={k} href={`#${k}`} ref={k === tab ? (n) => { n?.scrollIntoView({ block: "nearest", inline: "center" }); } : undefined} aria-current={k === tab ? "page" : undefined} className={`flex min-h-10 items-center rounded-md px-3 text-[14px] font-medium whitespace-nowrap ${k === tab ? "bg-raise text-ink" : "text-dim"}`}>{t}</a>)}</div>}</header>
      <main className="px-3 pt-3 pb-[calc(84px+env(safe-area-inset-bottom))] sm:px-5 lg:pb-8">{state && conn === "lost" && <div role="alert" className="panel mb-3 border-warn/50 p-4 text-[14px]"><b className="font-semibold text-warn">Prices have stopped.</b> {note || "The bot is not answering"}. Check that your PC is awake. To start the bot again, open <b className="font-semibold">Start ALPHA 2</b> in the ALPHA-2 folder on the PC and leave its window open. This page reconnects by itself.</div>}{state ? <Screen key={tab} state={state} setState={setState} log={log} symbol={symbol} setSymbol={setSymbol} go={go} /> : <div className="panel p-6 text-[14px] text-dim">{note || "Connecting to the trading engine"}</div>}</main>
    </div>
    <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-line bg-void/95 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden">{[...MAIN, ["engines", "More", BrainCircuit] as Any].map(([k, t, I]: Any) => { const on = k === tab || (k === "engines" && inMore); return <a key={k} href={`#${k}`} aria-current={on ? "page" : undefined} className={`flex min-h-15 flex-col items-center justify-center gap-1 text-[12px] font-medium ${on ? "text-cy" : "text-dim"}`}><I size={20} />{t}</a>; })}</nav>
  </div>;
}
