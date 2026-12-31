"use client";
import { Any } from "@/lib/api";

const STAGES: [string, string][] = [["scanning", "Scanning"], ["processing", "Processing data"], ["evaluating", "Evaluating strategies"], ["reviewing", "Adversarial review"], ["risk", "Risk validation"], ["executing", "Executing"], ["managing", "Managing position"], ["learning", "Learning"]];

/** Eight real engine stages. An arc lights only when the backend reports that stage; brightness fades with its age. */
export function Core({ state, log }: { state: Any; log: Any[] }) {
  const last: Record<string, Any> = {};
  for (const e of log) { const k = e.stage || (e.kind === "risk" ? "risk" : e.kind === "decision" ? "risk" : null); if (k && !last[k]) last[k] = e; }
  const now = state.wall, cur = state.killed ? "" : state.stage, R = 96;
  const arc = (i: number) => { const a = (i / 8) * 2 * Math.PI - Math.PI / 2 + 0.05, b = ((i + 1) / 8) * 2 * Math.PI - Math.PI / 2 - 0.05; return `M${120 + R * Math.cos(a)},${120 + R * Math.sin(a)} A${R},${R} 0 0 1 ${120 + R * Math.cos(b)},${120 + R * Math.sin(b)}`; };
  const c = state.killed ? "#fb7185" : state.running ? "#22d3ee" : "#fbbf24";
  return <div className="flex flex-col items-center gap-4 sm:flex-row sm:gap-6">
    <svg viewBox="0 0 240 240" className="w-52 shrink-0" role="img" aria-label={`Engine stage: ${cur || "stopped"}`}>
      <circle cx="120" cy="120" r="78" fill="none" stroke="#1d2531" />
      <circle cx="120" cy="120" r="112" fill="none" stroke="#1d2531" strokeDasharray="1 6" />
      {STAGES.map(([k], i) => { const e = last[k], age = e ? (now - e.wall) / 60000 : 1e9, on = k === cur; return <g key={k}><path d={arc(i)} fill="none" stroke="#1d2531" strokeWidth="5" />{(on || age < 60) && <path key={e?.wall ?? 0} className="pulse" d={arc(i)} fill="none" stroke={on ? c : "#8b5cf6"} strokeWidth="5" opacity={on ? 1 : Math.max(0.25, 1 - age / 60)} />}</g>; })}
      <text x="120" y="112" textAnchor="middle" fill="#e8edf4" fontSize="17" fontWeight="600">{state.killed ? "Stopped" : state.running ? "Active" : "Paused"}</text>
      <text x="120" y="134" textAnchor="middle" fill="#9aa7b8" fontSize="12">{state.counts.bars.toLocaleString()} bars read</text>
      <text x="120" y="151" textAnchor="middle" fill="#9aa7b8" fontSize="12">{state.cycle_ms != null ? `${state.cycle_ms < 10 ? state.cycle_ms.toFixed(1) : Math.round(state.cycle_ms)} ms per analysis` : "waiting for a close"}</text>
    </svg>
    <ol className="grid w-full grid-cols-2 gap-x-4 gap-y-1.5 text-[14px] sm:grid-cols-1">
      {STAGES.map(([k, t]) => { const e = last[k]; return <li key={k} className={`flex items-baseline justify-between gap-3 ${k === cur ? "text-ink" : "text-dim"}`}><span className="flex items-center gap-2"><i className="size-1.5 rounded-full" style={{ background: k === cur ? c : e ? "#8b5cf6" : "#2a3443" }} />{t}</span><span className="num text-[12px] text-faint">{e ? new Date(e.wall).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }) : ""}</span></li>; })}
    </ol>
  </div>;
}
