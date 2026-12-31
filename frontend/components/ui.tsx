"use client";
import { ReactNode, useId, useRef, useState } from "react";
import { Any } from "@/lib/api";

export function Panel({ title, right, children, className = "" }: { title?: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel p-4 min-w-0 ${className}`}>
    {(title || right) && <header className="mb-3 flex items-center justify-between gap-3">{title && <h2 className="text-[15px] font-semibold">{title}</h2>}{right}</header>}
    {children}
  </section>;
}
export function Stat({ label, value, sub, tone = "" }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return <div className="min-w-0"><div className="text-[13px] text-faint">{label}</div><div className={`num text-[19px] leading-7 font-medium ${tone}`}>{value}</div>{sub && <div className="text-[13px] text-dim">{sub}</div>}</div>;
}
export const tone = (v: Any) => v == null || Math.abs(v) < 1e-9 ? "" : v > 0 ? "text-up" : "text-dn";
const TAG: Record<string, string> = { good: "text-up border-up/35", bad: "text-dn border-dn/35", warn: "text-warn border-warn/35", cy: "text-cy border-cy/35", uv: "text-uv border-uv/35", mute: "text-dim border-line" };
export function Tag({ kind = "mute", children }: { kind?: string; children: ReactNode }) {
  return <span className={`inline-flex items-center rounded border px-1.5 py-px text-[12px] font-medium whitespace-nowrap ${TAG[kind]}`}>{children}</span>;
}
export const verdictKind = (v: string) => ({ APPROVE: "good", WAIT: "warn", REJECT: "bad", VALIDATED: "good", EXPERIMENTAL: "uv", RETIRED: "mute", CONTROL: "mute" } as Any)[v] || "mute";
export const regimeKind = (r: string) => r?.includes("bull") ? "good" : r?.includes("bear") ? "bad" : r === "abnormal" || r === "vol_expansion" ? "warn" : "mute";
export function Btn({ children, onClick, kind = "", disabled, type = "button" }: { children: ReactNode; onClick?: () => void; kind?: "" | "primary" | "danger"; disabled?: boolean; type?: "button" | "submit" }) {
  const c = kind === "primary" ? "bg-cy text-void border-cy hover:bg-cy/85" : kind === "danger" ? "border-dn/60 text-dn hover:bg-dn/10" : "border-line hover:bg-raise";
  return <button type={type} onClick={onClick} disabled={disabled} className={`min-h-11 rounded-lg border px-4 text-[14px] font-semibold transition-colors ${c}`}>{children}</button>;
}
export function Seg({ value, options, onChange, label }: { value: string; options: [string, string][]; onChange: (v: string) => void; label: string }) {
  return <div role="group" aria-label={label} className="scrollx flex rounded-lg border border-line bg-panel p-0.5">
    {options.map(([k, t]) => <button key={k} aria-pressed={k === value} onClick={() => onChange(k)} className={`min-h-10 flex-1 rounded-md px-3 text-[14px] font-medium whitespace-nowrap ${k === value ? "bg-raise text-ink" : "text-dim hover:text-ink"}`}>{t}</button>)}
  </div>;
}
export function Empty({ children }: { children: ReactNode }) { return <p className="py-2 text-[14px] text-dim">{children}</p>; }
export function Wait({ error }: { error?: string }) { return <div className="panel p-6 text-[14px] text-dim">{error || "Loading"}</div>; }
export function More({ head, children }: { head: ReactNode; children: ReactNode }) {
  const [o, set] = useState(false); const id = useId();
  return <div className="border-b border-line last:border-0"><button aria-expanded={o} aria-controls={id} onClick={() => set(!o)} className="flex min-h-11 w-full items-start gap-3 py-2.5 text-left"><span className="min-w-0 flex-1">{head}</span><span aria-hidden className={`mt-1 text-faint transition-transform ${o ? "rotate-90" : ""}`}>›</span></button>{o && <div id={id} className="pb-4">{children}</div>}</div>;
}
export function Spark({ data }: { data: number[] }) {
  const lo = Math.min(...data), hi = Math.max(...data), W = 100, H = 28;
  const p = data.map((v, i) => `${(i / (data.length - 1)) * W},${H - 2 - ((v - lo) / (hi - lo || 1)) * (H - 4)}`).join(" ");
  return <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-7 w-24" aria-hidden><polyline points={p} fill="none" stroke="#9aa7b8" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /></svg>;
}

/** Line chart with crosshair. Series: {name, color, pts:[x,y][]}. One y axis only. */
export function Lines({ series, fmtX, fmtY, base, height = 200 }: { series: { name: string; color: string; pts: [number, number][] }[]; fmtX: (x: number) => string; fmtY: (y: number) => string; base?: number; height?: number }) {
  const ref = useRef<SVGSVGElement>(null); const [at, setAt] = useState<number | null>(null);
  const live = series.filter((s) => s.pts.length > 1);
  if (!live.length) return <Empty>Not enough history to draw yet.</Empty>;
  const xs = live.flatMap((s) => s.pts.map((p) => p[0])), ys = live.flatMap((s) => s.pts.map((p) => p[1])).concat(base ?? []);
  const x0 = Math.min(...xs), x1 = Math.max(...xs); let y0 = Math.min(...ys), y1 = Math.max(...ys); const pad = (y1 - y0) * 0.08 || Math.abs(y1) * 0.002 || 1; y0 -= pad; y1 += pad;
  const W = 640, H = height, X = (x: number) => ((x - x0) / (x1 - x0 || 1)) * W, Y = (y: number) => H - ((y - y0) / (y1 - y0)) * H;
  const near = (s: [number, number][]) => at == null ? null : s.reduce((a, b) => Math.abs(b[0] - at) < Math.abs(a[0] - at) ? b : a);
  const move = (e: React.PointerEvent) => { const r = ref.current!.getBoundingClientRect(); setAt(x0 + ((e.clientX - r.left) / r.width) * (x1 - x0)); };
  const tk = [0.1, 0.5, 0.9].map((k) => y0 + (y1 - y0) * k);
  return <figure>
    {live.length > 1 && <figcaption className="mb-2 flex gap-4 text-[13px] text-dim">{live.map((s) => <span key={s.name} className="flex items-center gap-1.5"><i className="h-0.5 w-4" style={{ background: s.color }} />{s.name}</span>)}</figcaption>}
    <div className="flex gap-2">
      <div className="relative min-w-0 flex-1" style={{ height: H }}>
        <svg ref={ref} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-full w-full touch-pan-y" onPointerMove={move} onPointerDown={move} onPointerLeave={() => setAt(null)} role="img" aria-label={live.map((s) => `${s.name}: last value ${fmtY(s.pts[s.pts.length - 1][1])}`).join(". ")}>
          {tk.map((t) => <line key={t} x1="0" x2={W} y1={Y(t)} y2={Y(t)} stroke="#1d2531" vectorEffect="non-scaling-stroke" />)}
          {base != null && <line x1="0" x2={W} y1={Y(base)} y2={Y(base)} stroke="#728096" strokeDasharray="3 4" vectorEffect="non-scaling-stroke" />}
          {live.map((s) => <polyline key={s.name} points={s.pts.map((p) => `${X(p[0])},${Y(p[1])}`).join(" ")} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />)}
          {at != null && <line x1={X(near(live[0].pts)![0])} x2={X(near(live[0].pts)![0])} y1="0" y2={H} stroke="#728096" vectorEffect="non-scaling-stroke" />}
        </svg>
        {at != null && <div className="pointer-events-none absolute top-1 rounded-md border border-line bg-raise px-2.5 py-1.5 text-[13px]" style={(at - x0) / (x1 - x0) > 0.5 ? { left: 4 } : { right: 4 }}>
          <div className="text-faint">{fmtX(near(live[0].pts)![0])}</div>{live.map((s) => <div key={s.name} className="num flex items-center gap-2"><i className="h-0.5 w-3" style={{ background: s.color }} />{fmtY(near(s.pts)![1])}</div>)}</div>}
      </div>
      <div className="num relative w-16 shrink-0 text-[12px] text-faint" style={{ height: H }}>{tk.map((t) => <span key={t} className="absolute -translate-y-1/2" style={{ top: Y(t) }}>{fmtY(t)}</span>)}</div>
    </div>
    <div className="num mt-1 flex justify-between pr-18 text-[12px] text-faint"><span>{fmtX(x0)}</span><span>{fmtX(x1)}</span></div>
  </figure>;
}
