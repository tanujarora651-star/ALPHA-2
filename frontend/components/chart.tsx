"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, HistogramSeries, LineSeries, LineStyle, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { Maximize2, Minimize2, Minus, MoveVertical, Plus } from "lucide-react";
import { Any, coin, px, signed, time, useApi, words } from "@/lib/api";
import { Empty, Panel, Seg, Tag, Wait } from "./ui";

/** Draws gap and order-block zones, the volume profile and the chosen trade setup under the candles. */
class Overlay {
  chart?: IChartApi; series?: ISeriesApi<"Candlestick">; redraw?: () => void; d: Any = null; setup: Any = null; show = { zones: true, profile: true };
  attached(p: Any) { this.chart = p.chart; this.series = p.series; this.redraw = p.requestUpdate; }
  detached() { this.chart = undefined; }
  updateAllViews() {}
  paneViews() {
    const o = this;
    return [{ zOrder: () => "bottom" as const, renderer: () => ({ draw(t: Any) { t.useMediaCoordinateSpace(({ context: c, mediaSize: m }: Any) => {
      if (!o.d || !o.chart || !o.series) return;
      const X = (v: number) => o.chart!.timeScale().timeToCoordinate(v as Time), Y = (v: number) => o.series!.priceToCoordinate(v);
      if (o.show.zones) for (const z of o.d.zones) {
        const a = X(z.from) ?? 0, b = X(z.to) ?? m.width, y = Y(z.hi), w = Y(z.lo); if (y == null || w == null) continue;
        c.fillStyle = z.side > 0 ? "rgba(52,211,153,.10)" : "rgba(251,113,133,.10)"; c.fillRect(a, y, b - a, Math.max(1, w - y));
        c.fillStyle = z.side > 0 ? "rgba(52,211,153,.75)" : "rgba(251,113,133,.75)"; c.font = "10px IBM Plex Mono"; c.fillText(z.kind === "ob" ? "OB" : "FVG", a + 3, y + 10);
      }
      const q = o.setup;
      if (q) {
        const x0 = X(q.t0) ?? 0, x1 = Math.max(x0 + 24, (q.t1 ? X(q.t1) : null) ?? m.width), e = Y(q.entry), s = Y(q.first_stop), t = Y(q.tps[q.tps.length - 1]);
        if (e != null && s != null && t != null) { c.fillStyle = "rgba(52,211,153,.13)"; c.fillRect(x0, Math.min(e, t), x1 - x0, Math.abs(t - e)); c.fillStyle = "rgba(251,113,133,.16)"; c.fillRect(x0, Math.min(e, s), x1 - x0, Math.abs(s - e)); c.fillStyle = "#e8edf4"; c.fillRect(x0, Math.min(s, t), 1.5, Math.abs(t - s)); }
      }
      if (o.show.profile) { const p = o.d.profile, mx = Math.max(...p.vol); p.vol.forEach((v: number, i: number) => { const y = Y(p.edges[i + 1]), w = Y(p.edges[i]); if (y == null || w == null) return; const inVA = p.edges[i] >= p.val - 1e-9 && p.edges[i + 1] <= p.vah + 1e-9; c.fillStyle = inVA ? "rgba(139,92,246,.26)" : "rgba(114,128,150,.18)"; const L = (v / mx) * m.width * 0.16; c.fillRect(m.width - L, y + 0.5, L, Math.max(1, w - y - 1)); }); }
    }); } }) }];
  }
}

export const STATE: Record<string, [string, string]> = { position: ["Paper trade open", "good"], waiting: ["New signal", "cy"], running: ["Signal active, not traded", "warn"], closed: ["Last signal finished", "mute"], none: ["No signal", "mute"] };
const WHY: Record<string, string> = { stop: "hit its stop", trail_stop: "closed on the trailing stop", tp3: "reached its last target", time: "ran out of time" };
export const ACTIVE = ["position", "waiting", "running"];

function SetupRow({ x, on, pick }: { x: Any; on: boolean; pick: () => void }) {
  const [t, kind] = STATE[x.state], act = ACTIVE.includes(x.state);
  return <li className="border-b border-line py-3 first:pt-0 last:border-0 last:pb-0">
    <div className="flex flex-wrap items-center gap-2"><b className="font-semibold">{words(x.strategy)}</b><span className="text-[13px] text-dim">{x.timeframe} candles</span><Tag kind={kind}>{t}</Tag>{x.proof !== "VALIDATED" && <Tag kind="uv">Unproven</Tag>}{x.side && <Tag kind={x.side > 0 ? "good" : "bad"}>{x.side > 0 ? "Long" : "Short"}</Tag>}
      {x.entry && <button onClick={pick} aria-pressed={on} className={`ml-auto min-h-10 rounded-md border px-3 text-[13px] font-medium ${on ? "border-cy/40 text-ink" : "border-line text-dim hover:text-ink"}`}>{on ? "Shown on chart" : act ? "Show on chart" : "Show last signal"}</button>}</div>
    {x.entry && <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-[13px]"><span className="text-dim">Signal <span className="num text-ink">{time(x.opened)}</span></span><span className="text-dim">Entry <span className="num text-ink">{px(x.entry)}</span></span><span className="text-dim">Stop <span className="num text-dn">{px(x.state === "closed" ? x.first_stop : x.stop)}</span></span><span className="text-dim">Targets <span className="num text-up">{x.tps.map(px).join(" / ")}</span></span></div>}
    {act ? <p className="mt-1.5 text-[13px] text-dim">{x.note}{x.hit ? `. ${x.hit} of ${x.tps.length} targets reached` : ""}</p> : <>
      {x.state === "closed" && <p className="mt-1.5 text-[13px] text-dim">By the strategy&apos;s own rules it {WHY[x.why] || "ended"} on {time(x.closed)} at {signed(x.net_r, 2, "R")} after fees.</p>}
      <p className="mt-1.5 text-[13px] text-faint">Why there is no new signal. Next check {time(x.next_check)}.</p><ul className="mt-1 space-y-0.5 text-[13px]">{x.checks.map((c: Any) => <li key={c.text} className="flex gap-2 text-dim"><span className={c.ok ? "text-up" : "text-warn"}>{c.ok ? "Met" : "Not met"}</span><span>{c.text}</span></li>)}</ul></>}
  </li>;
}

export function Charts({ state, symbol, setSymbol }: { state: Any; symbol: string; setSymbol: (s: string) => void }) {
  const [tf, setTf] = useState("1h"), [full, setFull] = useState(false), [show, setShow] = useState({ zones: true, profile: true, averages: true });
  const [pick, setPick] = useState(""), [free, setFree] = useState(false), [ready, setReady] = useState(false);
  const m = state.markets.find((x: Any) => x.symbol === symbol), live = m?.candles?.[tf];
  const { data, error, reload } = useApi(`/api/candles?symbol=${symbol}&tf=${tf}`, 30000);
  const { data: sets, error: setsErr, reload: again } = useApi(`/api/setups?symbol=${symbol}`, 15000);
  const box = useRef<HTMLDivElement>(null), r = useRef<Any>(null);
  const cur = sets && (sets.find((x: Any) => x.strategy === pick && x.entry) || (pick ? null : ACTIVE.map((k) => sets.find((x: Any) => x.state === k)).find(Boolean)));
  const [wall, setWall] = useState(0), tick = useRef({ p: 0, up: true });
  const price = live ? live[4] : m?.price, stale = m && m.age_s > 20;

  useEffect(() => {
    const el = box.current; if (!el) return;
    const off = -new Date().getTimezoneOffset() * 60, loc = (t: Any) => new Date((t + off) * 1000).toISOString();
    const chart = createChart(el, { autoSize: true, layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#9aa7b8", fontFamily: "IBM Plex Mono, monospace", fontSize: 11, panes: { separatorColor: "#1d2531" } },
      grid: { vertLines: { color: "#12171f" }, horzLines: { color: "#12171f" } }, rightPriceScale: { borderColor: "#1d2531" }, crosshair: { mode: 0 }, handleScale: { mouseWheel: false }, handleScroll: { mouseWheel: false, pressedMouseMove: false },
      localization: { timeFormatter: (t: Any) => loc(t).slice(0, 16).replace("T", " ") }, timeScale: { borderColor: "#1d2531", timeVisible: true, tickMarkFormatter: (t: Any, k: number) => (k < 3 ? loc(t).slice(5, 10) : loc(t).slice(11, 16)) } });
    const cs = chart.addSeries(CandlestickSeries, { upColor: "#34d399", downColor: "#fb7185", wickUpColor: "#34d399", wickDownColor: "#fb7185", borderVisible: false });
    const line = (color: string, w: 1 | 2 = 1) => chart.addSeries(LineSeries, { color, lineWidth: w, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const e50 = line("#22d3ee"), e200 = line("#a78bfa"), vw = line("#fbbf24");
    const vol = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "volume" } }, 1);
    const cvd = chart.addSeries(LineSeries, { color: "#22d3ee", lineWidth: 2, priceLineVisible: false, priceFormat: { type: "volume" } }, 2);
    chart.panes()[0].setStretchFactor(6); chart.panes()[1].setStretchFactor(1); chart.panes()[2].setStretchFactor(1.4);
    const ov = new Overlay(); cs.attachPrimitive(ov as Any);
    r.current = { chart, cs, e50, e200, vw, vol, cvd, ov, marks: createSeriesMarkers(cs, []), lines: [] as Any[], key: "", first: 0, last: 0, touched: false, span: () => (el.clientWidth < 500 ? 55 : 110) };
    // Our own mouse drag: the library drops the first moves, which loses quick drags, and ignores up and down while the scale fits itself.
    const ps = () => cs.priceScale(), sync = () => setTimeout(() => setFree(!ps().options().autoScale), 0);
    let g: Any = null, was = true;
    const down = (e: PointerEvent) => {
      const b = el.getBoundingClientRect(), v = chart.timeScale().getVisibleLogicalRange();
      if (e.button || !v || !(e.target instanceof HTMLCanvasElement) || e.clientX > b.right - ps().width() || e.clientY > b.bottom - chart.timeScale().height()) return;
      r.current.touched = true; was = !!ps().options().autoScale;
      if (e.pointerType === "touch") { ps().applyOptions({ autoScale: false }); g = { touch: true, y: e.clientY }; return; }
      const h = chart.panes()[0].getHeight(); g = { x: e.clientX, y: e.clientY, v, h, w: Math.max(50, chart.timeScale().width()), p: e.clientY - b.top < h ? ps().getVisibleRange() : null, up: false };
    };
    const move = (e: PointerEvent) => {
      if (!g || g.touch) return;
      const dx = ((e.clientX - g.x) / g.w) * (g.v.to - g.v.from), dy = e.clientY - g.y;
      chart.timeScale().setVisibleLogicalRange({ from: g.v.from - dx, to: g.v.to - dx });
      if (g.p && (g.up || Math.abs(dy) > 12)) { g.up = true; const m = ps().options().scaleMargins, d = (dy / (g.h * (1 - m.top - m.bottom))) * (g.p.to - g.p.from); ps().setVisibleRange({ from: g.p.from + d, to: g.p.to + d }); }
    };
    const up = (e: PointerEvent) => { if (!g) return; if (g.touch && Math.abs(e.clientY - g.y) <= 10 && was) ps().applyOptions({ autoScale: true }); g = null; sync(); };
    el.addEventListener("pointerdown", down, true); window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", up);
    // Our own wheel: the library caps each step, which makes touchpads and fine wheels feel dead.
    const wheel = (e: WheelEvent) => {
      e.preventDefault(); const t = chart.timeScale(), v = t.getVisibleLogicalRange(), k = r.current; if (!v || !k) return; k.touched = true;
      const unit = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 300 : 1, dx = (e.shiftKey ? e.deltaY : e.deltaX) * unit, dy = e.shiftKey ? 0 : e.deltaY * unit, w = v.to - v.from, W = Math.max(50, t.width());
      if (Math.abs(dx) > Math.abs(dy)) { const m = (dx / W) * w; t.setVisibleLogicalRange({ from: v.from + m, to: v.to + m }); return; }
      const f = Math.exp(Math.max(-240, Math.min(240, dy)) * (e.ctrlKey ? 0.01 : 0.0022)), nw = Math.max(8, Math.min(k.times?.length + 60 || 1000, w * f)), at = Math.max(0, Math.min(1, (e.clientX - el.getBoundingClientRect().left) / W));
      t.setVisibleLogicalRange({ from: v.from + (w - nw) * at, to: v.to - (w - nw) * (1 - at) });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    const ro = new ResizeObserver(() => requestAnimationFrame(() => { const k = r.current; if (k?.n && !k.touched) k.chart.timeScale().setVisibleLogicalRange({ from: k.n - k.span(), to: k.n + 8 }); }));
    ro.observe(el);
    setReady(true);
    return () => { ro.disconnect(); window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", up); chart.remove(); r.current = null; setReady(false); };
  }, []);

  const fit = useCallback(() => { const k = r.current; if (!k) return; k.cs.priceScale().applyOptions({ autoScale: true }); setFree(false); k.touched = false; k.chart.timeScale().setVisibleLogicalRange({ from: k.n - k.span(), to: k.n + 8 }); }, []);
  const zoom = (f: number) => { const t = r.current?.chart.timeScale(), v = t?.getVisibleLogicalRange(); if (!v) return; r.current.touched = true; const w = Math.max(8, (v.to - v.from) * f), end = Math.min(v.to, r.current.n + 6); t.setVisibleLogicalRange({ from: end - w, to: end }); };

  useEffect(() => {
    const k = r.current; if (!k || !data) return;
    const key = `${data.symbol}${data.tf}`, ts = k.chart.timeScale(), n = data.candles.length, L = (a: Any[]) => a.map(([time, value]) => ({ time, value }));
    const same = k.key === key, at = same ? ts.getVisibleLogicalRange() : null, back = same && ts.scrollPosition() < 0, moved = same ? data.candles.findIndex((c: Any) => c[0] >= k.first) : 0;
    const shift = same && data.candles[0][0] > k.first ? -k.times.findIndex((t: number) => t >= data.candles[0][0]) : Math.max(0, moved);
    k.cs.setData(data.candles.map(([time, open, high, low, close]: Any) => ({ time, open, high, low, close })));
    k.vol.setData(data.candles.map(([time, o, , , c, value]: Any) => ({ time, value, color: c >= o ? "rgba(52,211,153,.45)" : "rgba(251,113,133,.45)" })));
    k.cvd.setData(L(data.cvd)); k.e50.setData(show.averages ? L(data.ema50) : []); k.e200.setData(show.averages ? L(data.ema200) : []); k.vw.setData(show.averages ? L(data.vwap) : []);
    k.ov.d = data; k.ov.show = show; k.key = key; k.first = data.candles[0][0]; k.times = data.candles.map((c: Any) => c[0]); k.last = k.times[n - 1]; k.n = n;
    if (!same) fit(); else if (at && back) ts.setVisibleLogicalRange({ from: at.from + shift, to: at.to + shift });      // keep the place the person scrolled to
    k.ov.redraw?.();
  }, [data, show, fit]);

  useEffect(() => {      // the unfinished candle, once a second
    const k = r.current; if (!k || !data || !live || k.key !== `${symbol}${tf}` || live[0] < k.last) return;
    const [time, open, high, low, close, value] = live;
    k.cs.update({ time, open, high, low, close }); k.vol.update({ time, value, color: close >= open ? "rgba(52,211,153,.45)" : "rgba(251,113,133,.45)" });
    if (time > k.last) k.n = k.times.length + 1;
  }, [live, data, show, symbol, tf]);
  useEffect(() => { if (live?.[0]) { const t = setTimeout(() => { reload(); again(); }, 2500); return () => clearTimeout(t); } }, [live?.[0], reload, again]);     // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const k = r.current; if (!k || !data) return;
    for (const x of k.lines) k.cs.removePriceLine(x); k.lines = [];
    const add = (p: number, title: string, color: string, style = LineStyle.Dashed, label = false) => p && k.lines.push(k.cs.createPriceLine({ price: p, title, color, lineWidth: 1, lineStyle: style, axisLabelVisible: label }));
    if (!cur) { add(data.levels.high50, "50-bar high", "#728096"); add(data.levels.low50, "50-bar low", "#728096"); }
    if (show.profile) add(data.profile.poc, "POC", "#8b5cf6", LineStyle.Dotted);
    const t0 = data.candles[0][0], step = data.candles[1][0] - t0, snap = (t: number) => Math.floor(t / 1000 / step) * step;
    const mk: Any[] = data.breaks.map(([time, d, ch]: Any) => ({ time, position: d > 0 ? "belowBar" : "aboveBar", color: d > 0 ? "#34d399" : "#fb7185", shape: d > 0 ? "arrowUp" : "arrowDown", text: ch ? "CHoCH" : "BOS", size: 0.6 }));
    for (const t of data.trades) {
      if (snap(t.opened) >= t0) mk.push({ time: snap(t.opened), position: "inBar", color: "#e8edf4", shape: "circle", text: `${t.side > 0 ? "Long" : "Short"} ${words(t.strategy)}`, size: 1 });
      if (t.closed && snap(t.closed) >= t0) mk.push({ time: snap(t.closed), position: "inBar", color: "#e8edf4", shape: "square", text: `Exit ${signed(t.net_r, 2, "R")}`, size: 1 });
    }
    k.ov.setup = null;
    if (cur) {
      const old = cur.state === "closed", S = old ? LineStyle.Dotted : LineStyle.Solid, end = k.last;
      add(cur.entry, "Entry", "#e8edf4", S, true); add(old ? cur.first_stop : cur.stop, "Stop", "#fb7185", S, true); cur.tps.forEach((p: number, i: number) => add(p, i < cur.hit ? `Target ${i + 1} reached` : `Target ${i + 1}`, "#34d399", i < cur.hit ? LineStyle.Dotted : S, true));
      k.ov.setup = { ...cur, t0: Math.max(t0, Math.min(end, snap(cur.opened))), t1: cur.closed ? Math.max(t0, Math.min(end, snap(cur.closed))) : null };
    }
    k.marks.setMarkers(mk.sort((a, b) => a.time - b.time)); k.ov.redraw?.();
  }, [data, show, cur]);

  useEffect(() => {      // while the scale fits itself, keep the levels near the price in view without flattening the candles
    const k = r.current; if (!k) return;
    k.cs.applyOptions({ autoscaleInfoProvider: (base: Any) => { const b = base(); if (!b?.priceRange || !cur) return b; const { minValue: lo, maxValue: hi } = b.priceRange, w = (hi - lo) * 0.45, v = [cur.entry, cur.first_stop, ...cur.tps].filter((x: number) => x > lo - w && x < hi + w); return { ...b, priceRange: { minValue: Math.min(b.priceRange.minValue, ...v), maxValue: Math.max(b.priceRange.maxValue, ...v) } }; } });
  }, [cur, ready]);

  useEffect(() => { const t = setInterval(() => setWall(Date.now()), 1000); return () => clearInterval(t); }, []);
  if (price && price !== tick.current.p) tick.current = { p: price, up: price >= tick.current.p };     // eslint-disable-line react-hooks/refs
  const secs = { "5m": 300, "15m": 900, "1h": 3600, "4h": 14400 }[tf] as number, left = wall ? secs - (Math.floor(wall / 1000) % secs) : 0, two = (n: number) => String(n).padStart(2, "0");
  const Tg = ({ k, t }: { k: keyof typeof show; t: string }) => <button aria-pressed={show[k]} onClick={() => setShow({ ...show, [k]: !show[k] })} className={`min-h-9 shrink-0 rounded-md border px-2.5 text-[13px] whitespace-nowrap ${show[k] ? "border-cy/40 text-ink" : "border-line text-faint"}`}>{t}</button>;
  const Ic = ({ label, on, children }: { label: string; on: () => void; children: React.ReactNode }) => <button aria-label={label} title={label} onClick={on} className="grid size-11 place-items-center rounded-lg border border-line hover:bg-raise">{children}</button>;
  return <div className={full ? "fixed inset-0 z-50 flex flex-col gap-2 bg-void p-2 pt-[max(8px,env(safe-area-inset-top))]" : "space-y-2"}>
    <div className="flex flex-wrap items-center gap-2">
      <div><Seg label="Market" value={symbol} onChange={(s) => { setPick(""); setSymbol(s); }} options={state.markets.map((x: Any) => x.symbol).sort().map((s: string) => [s, coin(s)])} /></div>
      <div className="max-sm:order-2"><Seg label="Timeframe" value={tf} onChange={setTf} options={["5m", "15m", "1h", "4h"].map((x) => [x, x])} /></div>
      <div className="ml-auto text-right max-sm:order-3"><div data-testid="price" className={`num text-[20px] leading-6 font-medium ${tick.current.up ? "text-up" : "text-dn"}`}>{px(price)}</div><div className={`text-[12px] ${stale ? "text-warn" : "text-dim"}`}>{stale ? `No new price for ${Math.round(m.age_s)}s` : `Live, candle closes in ${left >= 3600 ? `${Math.floor(left / 3600)}:` : ""}${two(Math.floor(left / 60) % 60)}:${two(left % 60)}`}</div></div>
      <span className="hidden gap-2 sm:flex"><Ic label="Zoom in" on={() => zoom(0.7)}><Plus size={18} /></Ic><Ic label="Zoom out" on={() => zoom(1.4)}><Minus size={18} /></Ic></span>
      <button onClick={fit} className={`flex max-sm:ml-auto min-h-11 items-center gap-2 rounded-lg border px-3 text-[14px] font-medium hover:bg-raise ${free ? "border-cy/50 text-cy" : "border-line"}`}><MoveVertical size={16} />Fit</button>
      <Ic label={full ? "Exit full screen" : "Full screen"} on={() => setFull(!full)}>{full ? <Minimize2 size={18} /> : <Maximize2 size={18} />}</Ic>
    </div>
    <div className={`scrollx flex items-center gap-2 text-[13px] text-dim ${full ? "max-sm:hidden" : ""}`}><Tg k="zones" t="Gaps and order blocks" /><Tg k="profile" t="Volume profile" /><Tg k="averages" t="Averages" />
      {show.averages && <span className="flex shrink-0 gap-3 whitespace-nowrap">{[["#22d3ee", "EMA 50"], ["#a78bfa", "EMA 200"], ["#fbbf24", "VWAP"]].map(([c, t]) => <span key={t} className="flex items-center gap-1.5"><i className="h-0.5 w-3.5" style={{ background: c }} />{t}</span>)}</span>}</div>
    <div data-testid="setup" className="scrollx flex shrink-0 items-center gap-2 text-[14px] max-sm:whitespace-nowrap sm:flex-wrap">{cur ? <><Tag kind={STATE[cur.state][1]}>{STATE[cur.state][0]}</Tag><span>{cur.side > 0 ? "Long" : "Short"} {coin(symbol)}, {words(cur.strategy)}</span>{cur.proof !== "VALIDATED" && <Tag kind="uv">Unproven strategy</Tag>}<span className="num text-[13px] text-dim">Entry {px(cur.entry)}, {cur.state !== "closed" && Math.abs(cur.stop - cur.first_stop) > 1e-9 ? "stop moved to" : "stop"} <span className="text-dn">{px(cur.state === "closed" ? cur.first_stop : cur.stop)}</span>, targets <span className="text-up">{cur.tps.map(px).join(" / ")}</span></span>{cur.timeframe !== tf && <button onClick={() => setTf(cur.timeframe)} className="min-h-9 shrink-0 rounded-md border border-line px-3 text-[13px] font-medium text-dim hover:text-ink">See it on {cur.timeframe}</button>}</> : sets ? <span className="text-dim">No active setup on {coin(symbol)}. The reasons are listed below the chart.</span> : <span className="text-dim">{setsErr || "Loading setups"}</span>}</div>
    <div className={`panel relative overflow-hidden ${full ? "min-h-0 flex-1" : "h-[calc(100dvh-345px-env(safe-area-inset-top)-env(safe-area-inset-bottom))] min-h-[320px] sm:h-[calc(100dvh-310px)] sm:min-h-[340px] lg:h-[calc(100dvh-215px)]"}`}><div ref={box} data-testid="chart" className="absolute inset-0" />{!data && <div className="absolute inset-3"><Wait error={error || "Loading candles"} /></div>}</div>
    {!full && <p className="text-[13px] text-faint">Wheel or pinch to zoom, drag to move in any direction, swipe sideways to go back in time. Fit returns to the latest candles. The last candle is still forming. Below the price: volume, then cumulative volume delta from exchange-reported taker trades. Structure labels appear three bars after a swing, once it is confirmed.</p>}
    {!full && <Panel title={`Trade setups on ${coin(symbol)}`}>{sets ? <><ul>{sets.map((x: Any) => <SetupRow key={x.strategy} x={x} on={cur?.strategy === x.strategy} pick={() => setPick(cur?.strategy === x.strategy ? "-" : x.strategy)} />)}</ul><p className="mt-3 border-t border-line pt-3 text-[13px] text-faint">Unproven means the strategy has not passed every validation test. These signals only ever trade simulated money.</p></> : <Empty>{setsErr || "Loading setups"}</Empty>}</Panel>}
    {!full && data && <Panel title="Levels"><div className="scrollx"><table><tbody>{[["50-bar high", data.levels.high50], ["Last swing high", data.levels.swing_high], ["Value area high", data.profile.vah], ["Point of control", data.profile.poc], ["Value area low", data.profile.val], ["Last swing low", data.levels.swing_low], ["50-bar low", data.levels.low50]].map(([t, v]: Any) => <tr key={t}><td className="text-dim">{t}</td><td className="num">{px(v)}</td><td className="num text-dim">{v && price ? signed((v / price - 1) * 100, 2, "%") : ""}</td></tr>)}</tbody></table></div></Panel>}
  </div>;
}
