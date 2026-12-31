"use client";
import { useEffect, useRef, useState } from "react";
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, HistogramSeries, LineSeries, LineStyle, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { Maximize2, Minimize2 } from "lucide-react";
import { Any, coin, px, signed, useApi } from "@/lib/api";
import { Empty, Panel, Seg, Wait } from "./ui";

/** Draws gap and order-block zones and the volume profile under the candles. */
class Overlay {
  chart?: IChartApi; series?: ISeriesApi<"Candlestick">; redraw?: () => void; d: Any = null; show = { zones: true, profile: true };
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
      if (o.show.profile) { const p = o.d.profile, mx = Math.max(...p.vol); p.vol.forEach((v: number, i: number) => { const y = Y(p.edges[i + 1]), w = Y(p.edges[i]); if (y == null || w == null) return; const inVA = p.edges[i] >= p.val - 1e-9 && p.edges[i + 1] <= p.vah + 1e-9; c.fillStyle = inVA ? "rgba(139,92,246,.26)" : "rgba(114,128,150,.18)"; const L = (v / mx) * m.width * 0.16; c.fillRect(m.width - L, y + 0.5, L, Math.max(1, w - y - 1)); }); }
    }); } }) }];
  }
}

export function Charts({ state, symbol, setSymbol }: { state: Any; symbol: string; setSymbol: (s: string) => void }) {
  const [tf, setTf] = useState("1h"), [full, setFull] = useState(false), [show, setShow] = useState({ zones: true, profile: true, averages: true });
  const { data, error } = useApi(`/api/candles?symbol=${symbol}&tf=${tf}`, 15000);
  const box = useRef<HTMLDivElement>(null), r = useRef<Any>(null);
  const m = state.markets.find((x: Any) => x.symbol === symbol);
  useEffect(() => {
    if (!box.current) return;
    const off = -new Date().getTimezoneOffset() * 60, loc = (t: Any) => new Date((t + off) * 1000).toISOString();
    const chart = createChart(box.current, { autoSize: true, layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#9aa7b8", fontFamily: "IBM Plex Mono, monospace", fontSize: 11, panes: { separatorColor: "#1d2531" } },
      grid: { vertLines: { color: "#12171f" }, horzLines: { color: "#12171f" } }, rightPriceScale: { borderColor: "#1d2531" }, crosshair: { mode: 0 },
      localization: { timeFormatter: (t: Any) => loc(t).slice(0, 16).replace("T", " ") }, timeScale: { borderColor: "#1d2531", timeVisible: true, tickMarkFormatter: (t: Any, k: number) => (k < 3 ? loc(t).slice(5, 10) : loc(t).slice(11, 16)) } });
    const cs = chart.addSeries(CandlestickSeries, { upColor: "#34d399", downColor: "#fb7185", wickUpColor: "#34d399", wickDownColor: "#fb7185", borderVisible: false });
    const line = (color: string, w: 1 | 2 = 1) => chart.addSeries(LineSeries, { color, lineWidth: w, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const e50 = line("#22d3ee"), e200 = line("#a78bfa"), vw = line("#fbbf24");
    const vol = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "volume" } }, 1);
    const cvd = chart.addSeries(LineSeries, { color: "#22d3ee", lineWidth: 2, priceLineVisible: false, priceFormat: { type: "volume" } }, 2);
    chart.panes()[0].setStretchFactor(6); chart.panes()[1].setStretchFactor(1); chart.panes()[2].setStretchFactor(1.4);
    const ov = new Overlay(); cs.attachPrimitive(ov as Any);
    r.current = { chart, cs, e50, e200, vw, vol, cvd, ov, marks: createSeriesMarkers(cs, []), lines: [] as Any[], key: "" };
    return () => { chart.remove(); r.current = null; };
  }, []);
  useEffect(() => {
    const k = r.current; if (!k || !data) return;
    const L = (a: Any[]) => a.map(([time, value]) => ({ time, value }));
    k.cs.setData(data.candles.map(([time, open, high, low, close]: Any) => ({ time, open, high, low, close })));
    k.vol.setData(data.candles.map(([time, o, , , c, value]: Any) => ({ time, value, color: c >= o ? "rgba(52,211,153,.45)" : "rgba(251,113,133,.45)" })));
    k.cvd.setData(L(data.cvd)); k.e50.setData(show.averages ? L(data.ema50) : []); k.e200.setData(show.averages ? L(data.ema200) : []); k.vw.setData(show.averages ? L(data.vwap) : []);
    k.ov.d = data; k.ov.show = show; k.ov.redraw?.();
    for (const x of k.lines) k.cs.removePriceLine(x); k.lines = [];
    const add = (price: number, title: string, color: string, style = LineStyle.Dashed) => price && k.lines.push(k.cs.createPriceLine({ price, title, color, lineWidth: 1, lineStyle: style, axisLabelVisible: false }));
    add(data.levels.high50, "50-bar high", "#728096"); add(data.levels.low50, "50-bar low", "#728096"); if (show.profile) add(data.profile.poc, "POC", "#8b5cf6", LineStyle.Dotted);
    const t0 = data.candles[0][0], step = data.candles[1][0] - t0, snap = (t: number) => Math.floor(t / 1000 / step) * step;
    const mk: Any[] = data.breaks.map(([time, d, ch]: Any) => ({ time, position: d > 0 ? "belowBar" : "aboveBar", color: d > 0 ? "#34d399" : "#fb7185", shape: d > 0 ? "arrowUp" : "arrowDown", text: ch ? "CHoCH" : "BOS", size: 0.6 }));
    for (const t of data.trades) {
      if (snap(t.opened) >= t0) mk.push({ time: snap(t.opened), position: "inBar", color: "#e8edf4", shape: "circle", text: `${t.side > 0 ? "Long" : "Short"} ${t.strategy}`, size: 1 });
      if (t.closed && snap(t.closed) >= t0) mk.push({ time: snap(t.closed), position: "inBar", color: "#e8edf4", shape: "square", text: `Exit ${signed(t.net_r, 2, "R")}`, size: 1 });
      if (t.status === "OPEN") { add(t.entry, "Entry", "#e8edf4", LineStyle.Solid); add(t.stop, "Stop", "#fb7185", LineStyle.Solid); t.tps?.forEach((p: Any, i: number) => !p.filled && add(p.price, `TP${i + 1}`, "#34d399", LineStyle.Solid)); }
    }
    k.marks.setMarkers(mk.sort((a, b) => a.time - b.time));
    const key = `${data.symbol}${data.tf}`; if (k.key !== key) { k.chart.timeScale().setVisibleLogicalRange({ from: data.candles.length - 130, to: data.candles.length + 6 }); k.key = key; }
  }, [data, show]);
  const Tg = ({ k, t }: { k: keyof typeof show; t: string }) => <button aria-pressed={show[k]} onClick={() => setShow({ ...show, [k]: !show[k] })} className={`min-h-10 rounded-md border px-3 text-[13px] ${show[k] ? "border-cy/40 text-ink" : "border-line text-faint"}`}>{t}</button>;
  return <div className={full ? "fixed inset-0 z-50 flex flex-col gap-2 bg-void p-2 pt-[max(8px,env(safe-area-inset-top))]" : "space-y-3"}>
    <div className="flex flex-wrap items-center gap-2">
      <Seg label="Market" value={symbol} onChange={setSymbol} options={state.markets.map((x: Any) => x.symbol).sort().map((s: string) => [s, coin(s)])} />
      <Seg label="Timeframe" value={tf} onChange={setTf} options={["5m", "15m", "1h", "4h"].map((x) => [x, x])} />
      <div className="num ml-auto text-right"><div className="text-[18px] font-medium">{px(m?.price)}</div></div>
      <button aria-label={full ? "Exit full screen" : "Full screen"} onClick={() => setFull(!full)} className="grid size-11 place-items-center rounded-lg border border-line hover:bg-raise">{full ? <Minimize2 size={18} /> : <Maximize2 size={18} />}</button>
    </div>
    <div className="flex flex-wrap items-center gap-2 text-[13px] text-dim"><Tg k="zones" t="Gaps and order blocks" /><Tg k="profile" t="Volume profile" /><Tg k="averages" t="Averages" />
      {show.averages && <span className="flex gap-3">{[["#22d3ee", "EMA 50"], ["#a78bfa", "EMA 200"], ["#fbbf24", "VWAP"]].map(([c, t]) => <span key={t} className="flex items-center gap-1.5"><i className="h-0.5 w-3.5" style={{ background: c }} />{t}</span>)}</span>}</div>
    <div className={`panel relative overflow-hidden ${full ? "min-h-0 flex-1" : "h-[62dvh] min-h-[380px]"}`}><div ref={box} className="absolute inset-0" />{error && !data && <div className="absolute inset-3"><Wait error={error} /></div>}</div>
    {!full && <p className="text-[13px] text-faint">Upper pane: closed candles. Middle: volume. Lower: cumulative volume delta from exchange-reported taker trades. Structure labels appear three bars after a swing, once it is confirmed.</p>}
    {!full && data && <Panel title="Levels"><div className="scrollx"><table><tbody>{[["50-bar high", data.levels.high50], ["Last swing high", data.levels.swing_high], ["Value area high", data.profile.vah], ["Point of control", data.profile.poc], ["Value area low", data.profile.val], ["Last swing low", data.levels.swing_low], ["50-bar low", data.levels.low50]].map(([t, v]: Any) => <tr key={t}><td className="text-dim">{t}</td><td className="num">{px(v)}</td><td className="num text-dim">{v && m ? signed((v / m.price - 1) * 100, 2, "%") : ""}</td></tr>)}</tbody></table></div></Panel>}
    {!full && !data && !error && <Empty>Loading candles</Empty>}
  </div>;
}
