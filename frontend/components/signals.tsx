"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries, LineStyle, type Time } from "lightweight-charts";
import { Minus, MoveHorizontal, Pause, Play, Plus, X } from "lucide-react";
import { Any, coin, pct, px, signed, time, usd, useApi, words } from "@/lib/api";
import { Btn, Empty, More, Panel, Seg, Stat, Tag, tone, Wait } from "./ui";

const clock = (t: number) => new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const PROOF: Record<string, [string, string]> = { VALIDATED: ["Validated", "good"], EXPERIMENTAL: ["Experimental", "uv"], FAILED: ["Failed history test", "bad"], CONTROL: ["Control", "mute"] };
const STATUS: Record<string, [string, string]> = { WAITING: ["Waiting for entry", "cy"], OPEN: ["Followed on paper", "warn"], CLOSED: ["Finished", "mute"], MISSED: ["Entry missed", "mute"], SKIPPED: ["Rejected", "mute"], VOID: ["Void, data gap", "warn"] };
const END: Record<string, string> = { stop: "Hit the stop", breakeven: "Target 1 reached, then back to entry", tp3: "Reached target 3", time: "Ran out of time" };
const GATE: Record<string, string> = { trades: "At least 150 trades", "mean R lower bound": "Profit even at the low end of the range", "profit factor": "Wins at least 1.1 times losses", "deflated Sharpe": "Better than luck, given how many rules were tried", "positive folds": "Profit in 60% of half-years", "1.5x cost": "Survives costs 1.5 times higher", "one minute late": "Survives entering a minute late" };
const TFS = ["1m", "3m", "5m", "15m", "1h", "4h"], STEP: Record<string, number> = { "1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400 };
const SideTag = ({ s }: { s: number }) => <Tag kind={s > 0 ? "good" : "bad"}>{s > 0 ? "Long" : "Short"}</Tag>;

/** Shades the entry zone, the risk and the reward of one setup. */
class Zones {
  chart: Any; series: Any; redraw?: () => void; card: Any = null; step = 60;
  attached(p: Any) { this.chart = p.chart; this.series = p.series; this.redraw = p.requestUpdate; }
  detached() { this.chart = null; }
  updateAllViews() {}
  paneViews() {
    return [{ zOrder: () => "bottom" as const, renderer: () => ({ draw: (t: Any) => t.useMediaCoordinateSpace(({ context: c, mediaSize: m }: Any) => {
      const k = this.card; if (!k || !this.chart) return;
      const X = (v: number) => this.chart.timeScale().timeToCoordinate((Math.floor(v / 1000 / this.step) * this.step) as Time), Y = (v: number) => this.series.priceToCoordinate(v);
      const x0 = X(k.ts) ?? 0, x1 = Math.max(x0 + 28, (k.closed ? X(k.closed) : null) ?? m.width), box = (a: number, b: number, f: string) => { const p = Y(a), q = Y(b); if (p == null || q == null) return; c.fillStyle = f; c.fillRect(x0, Math.min(p, q), x1 - x0, Math.max(1, Math.abs(p - q))); };
      box(k.plan.ref, k.plan.tps[2], "rgba(52,211,153,.10)"); box(k.plan.ref, k.plan.stop, "rgba(251,113,133,.13)"); box(k.plan.zone[0], k.plan.zone[1], "rgba(34,211,238,.28)");
    }) }) }];
  }
}

function Chart({ data, live, card, tf, id, tall = true }: { data: Any; live?: Any; card: Any; tf: string; id: string; tall?: boolean }) {
  const box = useRef<HTMLDivElement>(null), r = useRef<Any>(null);
  useEffect(() => {
    const el = box.current; if (!el) return;
    const off = -new Date().getTimezoneOffset() * 60, loc = (t: Any) => new Date((t + off) * 1000).toISOString();
    const chart = createChart(el, { autoSize: true, layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#9aa7b8", fontFamily: "IBM Plex Mono, monospace", fontSize: 11 }, grid: { vertLines: { color: "#12171f" }, horzLines: { color: "#12171f" } },
      rightPriceScale: { borderColor: "#1d2531" }, crosshair: { mode: 0 }, handleScroll: { vertTouchDrag: false }, localization: { timeFormatter: (t: Any) => loc(t).slice(0, 16).replace("T", " ") },
      timeScale: { borderColor: "#1d2531", timeVisible: true, tickMarkFormatter: (t: Any, k: number) => (k < 3 ? loc(t).slice(5, 10) : loc(t).slice(11, 16)) } });
    const cs = chart.addSeries(CandlestickSeries, { upColor: "#34d399", downColor: "#fb7185", wickUpColor: "#34d399", wickDownColor: "#fb7185", borderVisible: false });
    const line = (color: string) => chart.addSeries(LineSeries, { color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const vw = line("#fbbf24"), e20 = line("#22d3ee"), z = new Zones(); cs.attachPrimitive(z as Any);
    r.current = { chart, cs, vw, e20, z, marks: createSeriesMarkers(cs, []), lines: [], key: "", n: 0, last: 0, span: () => (el.clientWidth < 500 ? 60 : 130) };
    return () => { chart.remove(); r.current = null; };
  }, []);
  const fit = useCallback(() => { const k = r.current; if (!k) return; k.cs.priceScale().applyOptions({ autoScale: true }); k.chart.timeScale().setVisibleLogicalRange({ from: k.n - k.span(), to: k.n + 6 }); }, []);
  const zoom = (f: number) => { const t = r.current?.chart.timeScale(), v = t?.getVisibleLogicalRange(); if (!v) return; const w = Math.max(8, (v.to - v.from) * f), end = Math.min(v.to, r.current.n + 6); t.setVisibleLogicalRange({ from: end - w, to: end }); };
  useEffect(() => {
    const k = r.current; if (!k || !data?.candles?.length) return;
    const key = id, same = k.key === key, ts = k.chart.timeScale(), at = same ? ts.getVisibleLogicalRange() : null, back = same && ts.scrollPosition() < 0, first = data.candles[0][0], shift = same && first !== k.first ? data.candles.findIndex((c: Any) => c[0] >= k.first) - Math.max(0, k.times.findIndex((t: number) => t >= first)) : 0, L = (a: Any[]) => a.map(([time, value]: Any) => ({ time, value }));
    k.cs.setData(data.candles.map(([time, open, high, low, close]: Any) => ({ time, open, high, low, close }))); k.vw.setData(L(data.vwap || [])); k.e20.setData(L(data.ema20 || []));
    k.n = data.candles.length; k.last = data.candles[k.n - 1][0]; k.key = key; k.first = first; k.times = data.candles.map((c: Any) => c[0]);
    if (!same) fit(); else if (back && at) ts.setVisibleLogicalRange({ from: at.from + shift, to: at.to + shift });            // keep the place the person scrolled to
  }, [data, id, fit]);
  useEffect(() => {
    const k = r.current; if (!k || !data || !live || k.key !== id || live[0] < k.last) return;
    const [time, open, high, low, close] = live; k.cs.update({ time, open, high, low, close });
  }, [live, data, id]);
  useEffect(() => {
    const k = r.current; if (!k || !data?.candles?.length) return;
    for (const l of k.lines) k.cs.removePriceLine(l); k.lines = [];
    k.z.card = card; k.z.step = STEP[tf]; const mk: Any[] = [], t0 = data.candles[0][0], snap = (t: number) => Math.floor(t / 1000 / STEP[tf]) * STEP[tf];
    if (card) {
      const p = card.plan, add = (price: number, title: string, color: string, s = LineStyle.Solid) => k.lines.push(k.cs.createPriceLine({ price, title, color, lineWidth: 1, lineStyle: s, axisLabelVisible: true }));
      add(p.zone[p.side > 0 ? 1 : 0], "Entry limit", "#22d3ee", LineStyle.Dashed); add(p.stop, "Stop", "#fb7185"); p.tps.forEach((v: number, i: number) => add(v, `TP${i + 1}`, "#34d399", i < (card.result?.hit || 0) ? LineStyle.Dotted : LineStyle.Solid));
      const put = (t: number, text: string, shape: string) => { const s = snap(t); if (s >= t0 && s <= k.last) mk.push({ time: s, position: "inBar", color: "#e8edf4", shape, text, size: 1 }); };
      if (card.result?.entry_ts) put(card.result.entry_ts, "Paper entry", "circle"); if (card.status === "CLOSED") put(card.closed - 60000, `Exit ${signed(card.net_r, 2, "R")}`, "square");
    }
    k.marks.setMarkers(mk.sort((a, b) => a.time - b.time));
    k.cs.applyOptions({ autoscaleInfoProvider: (base: Any) => { const b = base(); if (!b?.priceRange || !card) return b; const v = [card.plan.stop, ...card.plan.tps, ...card.plan.zone], { minValue: lo, maxValue: hi } = b.priceRange, w = (hi - lo) * 0.8, u = v.filter((x: number) => x > lo - w && x < hi + w); return { ...b, priceRange: { minValue: Math.min(lo, ...u), maxValue: Math.max(hi, ...u) } }; } });
    k.z.redraw?.();
  }, [card, data, tf]);
  const Ic = ({ label, on, children }: Any) => <button aria-label={label} title={label} onClick={on} className="grid size-11 place-items-center rounded-lg border border-line bg-void/80 hover:bg-raise">{children}</button>;
  return <div className={`panel relative overflow-hidden ${tall ? "h-[46dvh] min-h-[300px] lg:h-[54dvh]" : "h-[300px]"}`}><div ref={box} data-testid="sig-chart" className="absolute inset-0" />
    <div className="absolute top-2 left-2 z-10 flex gap-1.5"><Ic label="Zoom in" on={() => zoom(0.7)}><Plus size={17} /></Ic><Ic label="Zoom out" on={() => zoom(1.4)}><Minus size={17} /></Ic><Ic label="Latest candles" on={fit}><MoveHorizontal size={17} /></Ic></div></div>;
}

function Levels({ c }: { c: Any }) {
  const p = c.plan, up = p.side > 0;
  return <>
    <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-[14px] sm:grid-cols-4">
      <div className="col-span-2"><dt className="text-[13px] text-faint">Entry zone</dt><dd className="num">{px(p.zone[0])} to {px(p.zone[1])}</dd></div>
      <div><dt className="text-[13px] text-faint">Stop</dt><dd className="num text-dn">{px(p.stop)} <span className="text-[12px] text-dim">({pct(p.risk_pct, 2)})</span></dd></div>
      <div><dt className="text-[13px] text-faint">Setup expires</dt><dd className="num">{clock(c.expires)}</dd></div></dl>
    <div className="mt-3 overflow-hidden rounded-lg border border-line text-[13px]"><div className="grid grid-cols-3 divide-x divide-line">{p.tps.map((v: number, i: number) => <div key={i} className="p-2"><div className="text-faint">TP{i + 1}{i < (c.result?.hit || 0) ? " reached" : ""}</div><div className="num text-[14px] text-up">{px(v)}</div><div className={`num ${p.net_rr[i] < 1 ? "text-warn" : "text-dim"}`}>{p.net_rr[i].toFixed(2)} net R:R</div></div>)}</div></div>
    <ul className="mt-3 space-y-1 text-[13px] text-dim"><li><b className="font-semibold text-ink">Trigger:</b> a new minute opens inside the zone before the setup expires.</li><li><b className="font-semibold text-ink">Invalid if:</b> price trades {up ? "at or below" : "at or above"} {px(p.stop)}. Closed after {p.hold_min} minutes at the latest.</li><li><b className="font-semibold text-ink">Costs:</b> fees, slippage and funding take {pct(p.cost_r, 0)} of the amount risked. Net R:R already includes them.</li></ul></>;
}

function Card({ c, on, pick, replay }: { c: Any; on?: boolean; pick?: () => void; replay: () => void }) {
  const [t, k] = STATUS[c.status], [pt, pk] = PROOF[c.proof], x = c.context, r = c.result;
  return <article data-testid="setup-card" className={`panel p-4 ${on ? "border-cy/50" : ""}`}>
    <header className="flex flex-wrap items-center gap-2"><SideTag s={c.side} /><b className="font-semibold">{coin(c.symbol)}</b><span className="text-[14px]">{words(c.family)}</span><Tag kind={k}>{t}</Tag><Tag kind={pk}>{pt}</Tag></header>
    <p className="mt-1 text-[13px] text-faint">{c.mode === "SCALP" ? "Scalp" : "Intraday"} on {c.tf} candles, seen {time(c.ts)}. {c.venue === "futures" ? "Futures" : "Spot"} prices.{c.source === "backfill" ? " Worked out afterwards from real prices, so it is not evidence." : ""}</p>
    {c.why && <p className="mt-2 text-[14px] text-warn">{c.why}.</p>}
    {c.status === "CLOSED" && <p className="mt-2 text-[14px]"><span className={`num font-medium ${tone(c.net_r)}`}>{signed(c.net_r, 2, "R")}</span> after costs. {END[r.reason] || words(r.reason)}.</p>}
    {c.status !== "SKIPPED" && <Levels c={c} />}
    <div className="mt-2 border-t border-line"><More head={<span className="text-[14px] text-dim">{x.for.length} points for, {x.against.length} against</span>}>{c.status === "SKIPPED" && <Levels c={c} />}<div className="mt-3 grid gap-3 text-[13px] sm:grid-cols-2"><div><h4 className="font-semibold text-up">For</h4><ul className="mt-1 space-y-1 text-dim">{x.for.map((y: string) => <li key={y}>{y}</li>)}</ul></div><div><h4 className="font-semibold text-dn">Against</h4><ul className="mt-1 space-y-1 text-dim">{x.against.map((y: string) => <li key={y}>{y}</li>)}</ul></div></div></More></div>
    <div className="mt-2 flex gap-2">{pick && <Btn onClick={pick}>{on ? "Hide from chart" : "Show on chart"}</Btn>}<Btn onClick={replay}>Replay</Btn></div>
  </article>;
}

function Replay({ id, close }: { id: string; close: () => void }) {
  const { data, error } = useApi(`/api/signals/replay?id=${encodeURIComponent(id)}`);
  const [i, setI] = useState(0), [run, setRun] = useState(true), n = data?.bars.length || 0, c = data?.card;
  const start = n ? Math.max(1, data.bars.findIndex((b: Any) => b[0] * 1000 >= c.ts)) : 0;
  useEffect(() => { if (n) setI(start); }, [n, start]);
  useEffect(() => { if (!run || !n || i >= n) return; const t = setTimeout(() => setI(i + 1), 350); return () => clearTimeout(t); }, [run, i, n]);
  useEffect(() => { const k = (e: KeyboardEvent) => e.key === "Escape" && close(); window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k); }, [close]);
  const shown = useMemo(() => ({ candles: data?.bars.slice(0, i) || [] }), [data, i]), now = n && i ? data.bars[i - 1][0] * 1000 + 60000 : 0, r = c?.result;
  const masked = useMemo(() => c && { ...c, closed: c.closed && now >= c.closed ? c.closed : null, status: c.closed && now >= c.closed ? c.status : "OPEN", result: r && now >= r.entry_ts + 60000 ? { ...r, hit: now >= (c.closed || Infinity) ? r.hit : 0 } : null }, [c, now, r]);
  const say = !c ? "" : now <= c.ts ? "The signal candle has just closed" : c.status === "SKIPPED" ? "This setup was rejected, so it was not followed" : c.closed && now >= c.closed ? (c.status === "CLOSED" ? `${END[r.reason] || words(r.reason)}: ${signed(c.net_r, 2, "R")} after costs` : c.why || "Finished") : r && now > r.entry_ts ? `In the trade from ${px(r.entry)}` : "Waiting for the entry zone";
  return <div role="dialog" aria-modal="true" aria-label="Replay" className="fixed inset-0 z-50 overflow-y-auto bg-void p-3 pt-[max(12px,env(safe-area-inset-top))] pb-[max(12px,env(safe-area-inset-bottom))]"><div className="mx-auto max-w-3xl space-y-3">
    <div className="flex items-center gap-2"><h2 className="text-[17px] font-semibold">Replay{c ? `: ${c.side > 0 ? "long" : "short"} ${coin(c.symbol)}` : ""}</h2><Tag kind="warn">Past prices</Tag><button aria-label="Close replay" onClick={close} className="ml-auto grid size-11 place-items-center rounded-lg border border-line"><X size={18} /></button></div>
    {!data ? <Wait error={error || "Loading the minutes"} /> : !n ? <Wait error={data.why} /> : <>
      <Chart data={shown} card={masked} tf="1m" id={`r${id}`} /><p data-testid="replay-say" className="text-[14px]"><span className="num text-dim">{time(now)}</span> {say}</p>
      <input type="range" aria-label="Position in the replay" min={1} max={n} value={i} onChange={(e) => { setRun(false); setI(+e.target.value); }} className="h-8 w-full accent-[#22d3ee]" />
      <div className="flex gap-2"><Btn kind="primary" onClick={() => { if (i >= n) setI(start); setRun(!run || i >= n); }}><span className="flex items-center gap-2">{run && i < n ? <Pause size={16} /> : <Play size={16} />}{run && i < n ? "Pause" : i >= n ? "Play again" : "Play"}</span></Btn><Btn onClick={() => { setRun(false); setI(Math.min(n, i + 1)); }}>One minute on</Btn></div><Levels c={c} /></>}
  </div></div>;
}

function Desk({ d, symbol, setSymbol, replay }: { d: Any; symbol: string; setSymbol: (s: string) => void; replay: (id: string) => void }) {
  const [mode, setMode] = useState("SCALP"), [tf, setTf] = useState("5m"), [pick, setPick] = useState<string | null>(null), [f, setF] = useState("active");
  const m = d.markets.find((x: Any) => x.symbol === symbol), v = m.verdicts[mode], q = m.live, bad = m.problems.length > 0, k = m.candles[tf];
  const { data, error, reload } = useApi(d.stage === "live" ? `/api/signals/candles?symbol=${symbol}&tf=${tf}` : null, 30000);
  useEffect(() => { if (!k?.[0]) return; const t = setTimeout(reload, 5000); return () => clearTimeout(t); }, [k?.[0], reload]);     // eslint-disable-line react-hooks/exhaustive-deps
  const { data: past } = useApi(d.stage === "live" ? `/api/signals/journal?symbol=${symbol}&mode=${mode}&status=${f === "rejected" ? "SKIPPED" : "CLOSED,MISSED,VOID"}&limit=12` : null, 15000);
  const act = d.setups.filter((x: Any) => x.symbol === symbol && x.mode === mode), list = f === "active" ? act : past || [];
  const card = pick === "" ? null : [...act, ...(past || [])].find((x: Any) => x.id === pick) || act[0] || null;
  const tilt = (x: Any, a: string, b: string) => x == null ? "none yet" : Math.abs(x) < 0.1 ? "Even" : `${Math.round(50 + Math.abs(x) * 50)}% ${x > 0 ? a : b}`, tr = (x: Any) => x == null ? "n/a" : x > 0 ? "Up" : x < 0 ? "Down" : "Mixed";
  return <div className="space-y-3">
    <div className="grid gap-2 sm:grid-cols-2"><Seg label="Style" value={mode} onChange={(x) => { setMode(x); setPick(null); setTf(x === "SCALP" ? "5m" : "15m"); }} options={[["SCALP", "Scalp"], ["INTRADAY", "Intraday"]]} /><Seg label="Market" value={symbol} onChange={(s) => { setSymbol(s); setPick(null); }} options={d.markets.map((x: Any) => [x.symbol, coin(x.symbol)])} /></div>
    <section data-testid="verdict" className={`panel p-4 ${v.verdict === "NO TRADE" ? "" : "border-up/50"}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1"><h2 className={`text-[24px] leading-8 font-semibold ${v.verdict === "LONG" ? "text-up" : v.verdict === "SHORT" ? "text-dn" : "text-warn"}`}>{v.verdict === "NO TRADE" ? "No trade" : v.verdict === "LONG" ? "Long setup" : "Short setup"}</h2><Tag kind="cy">Paper only</Tag>{bad && <Tag kind="bad">Data not safe</Tag>}<span data-testid="sig-price" className="num ml-auto text-[20px]">{q.price ? px(q.price) : ""}</span></div>
      <ul className="mt-2 space-y-1 text-[14px] text-dim">{v.reasons.map((x: string) => <li key={x}>{x}.</li>)}</ul>
      <p className={`mt-2 text-[13px] ${bad ? "text-warn" : "text-faint"}`}>{d.feed}{q.age_s != null ? `, price ${q.age_s < 2 ? "updated just now" : `${Math.round(q.age_s)}s old`}` : ""}{m.last_close ? `, last closed minute ${clock(m.last_close)}` : ""}.{d.venue === "spot" ? " The history test used futures prices, so results here can differ slightly." : ""}</p></section>
    <Seg label="Candle size" value={tf} onChange={setTf} options={TFS.map((x) => [x, x])} />
    {data ? <Chart data={data} live={k} card={card} tf={tf} id={symbol + tf} /> : <Wait error={error || "Loading candles"} />}
    <p className="flex flex-wrap gap-x-4 text-[13px] text-faint">{card ? <span data-testid="on-chart" className="text-dim">On the chart: {card.side > 0 ? "long" : "short"}, {words(card.family)}, {STATUS[card.status][0].toLowerCase()}.</span> : <span data-testid="on-chart">No setup to draw right now.</span>}<span className="flex items-center gap-1.5"><i className="h-0.5 w-3.5 bg-cy" />20-candle average</span>{!["1h", "4h"].includes(tf) && <span className="flex items-center gap-1.5"><i className="h-0.5 w-3.5 bg-warn" />Session VWAP</span>}</p>
    {q.price && <Panel title={`${coin(symbol)} right now`}><div className="grid grid-cols-2 gap-3 sm:grid-cols-4">{[["1h trend", tr(m.trend?.["1h"])], ["4h trend", tr(m.trend?.["4h"])], ["Movement", m.vol_rank == null ? "n/a" : m.vol_rank < 0.3 ? "Quiet" : m.vol_rank > 0.7 ? "Lively" : "Normal", `more than ${pct(m.vol_rank, 0)} of recent candles`], ["Spread", `${q.spread_bps.toFixed(q.spread_bps < 0.1 ? 3 : 2)} bps`], ["Market orders, 60s", tilt(q.tape_tilt, "buying", "selling"), `${q.trades_60s} trades, ${usd(q.tape_usd, 0)}`], ["Order book", tilt(q.book_tilt, "bids", "asks"), "top 20 levels"], ["Funding", q.funding == null ? "No data" : pct(q.funding, 4), q.funding == null ? "spot has none; 0.01% assumed" : "per funding period"], ["Against Coinbase", q.ref_bps == null ? "No check" : `${signed(q.ref_bps, 0)} bps`]].map(([a, b, s]) => <Stat key={a} label={a!} value={<span className="text-[15px]">{b}</span>} sub={s && <span className="text-[12px]">{s}</span>} />)}</div><p className="mt-3 text-[13px] text-faint">Background only. Order book and funding readings have not been tested as signals.</p></Panel>}
    <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-[15px] font-semibold">{mode === "SCALP" ? "Scalp" : "Intraday"} setups</h2><div className="w-full sm:w-80"><Seg label="Show" value={f} onChange={setF} options={[["active", `Active ${act.length}`], ["done", "Finished"], ["rejected", "Rejected"]]} /></div></div>
    {list.length ? <div className="grid gap-3 lg:grid-cols-2">{list.map((c: Any) => <Card key={c.id} c={c} on={card?.id === c.id} pick={() => { setPick(card?.id === c.id ? "" : c.id); }} replay={() => replay(c.id)} />)}</div> : <Panel><Empty>{f === "active" ? `Nothing is being followed on ${coin(symbol)}. The rules are checked every minute, and most minutes have no setup.` : f === "rejected" ? "No setup has been rejected. Rejected means its rule was met but costs or data ruled it out." : "No setup has finished yet."}</Empty></Panel>}
  </div>;
}

function Journal({ replay }: { replay: (id: string) => void }) {
  const [sym, setSym] = useState(""), [st, setSt] = useState("CLOSED");
  const { data, error } = useApi(`/api/signals/journal?symbol=${sym}&status=${st}`, 15000), { data: log } = useApi(`/api/signals/decisions?symbol=${sym}&limit=60`, 15000);
  return <div className="space-y-3"><div className="grid gap-2 sm:grid-cols-2"><Seg label="Market" value={sym} onChange={setSym} options={[["", "All"], ["BTCUSDT", "BTC"], ["ETHUSDT", "ETH"], ["SOLUSDT", "SOL"], ["BNBUSDT", "BNB"]]} /><Seg label="Result" value={st} onChange={setSt} options={[["CLOSED", "Finished"], ["MISSED", "Missed"], ["SKIPPED", "Rejected"], ["", "All"]]} /></div>
    <Panel title="Paper journal">{!data ? <Empty>{error || "Loading"}</Empty> : !data.length ? <Empty>{st === "CLOSED" ? "No paper trade has finished yet. A setup only counts as evidence if it was written down live." : "Nothing here yet."}</Empty> : <ul>{data.map((c: Any) => <li key={c.id} className="border-b border-line last:border-0"><button onClick={() => replay(c.id)} className="flex min-h-14 w-full items-center gap-3 py-2 text-left"><SideTag s={c.side} /><span className="min-w-0 flex-1"><span className="block text-[14px]"><b className="font-semibold">{coin(c.symbol)}</b> {words(c.family)}, {c.tf}</span><span className="block text-[13px] text-dim">{time(c.ts)}. {c.status === "CLOSED" ? END[c.result.reason] || words(c.result.reason) : STATUS[c.status][0]}{c.status === "CLOSED" && !c.counts ? ". Worked out afterwards, not evidence" : ""}</span></span><span className={`num text-[15px] ${tone(c.net_r)}`}>{c.net_r == null ? "" : signed(c.net_r, 2, "R")}</span></button></li>)}</ul>}</Panel>
    <Panel title="Decision log">{log?.length ? <ul>{log.map((x: Any) => <li key={x.id} className="border-b border-line py-2 text-[14px] last:border-0"><span className="flex flex-wrap items-center gap-2"><span className="num text-[13px] text-faint">{time(x.ts)}</span><b className="font-semibold">{coin(x.symbol)}</b><span className="text-dim">{x.mode === "SCALP" ? "Scalp" : "Intraday"}</span><Tag kind={x.verdict === "NO TRADE" ? "warn" : "good"}>{words(x.verdict.toLowerCase())}</Tag></span><span className="mt-0.5 block text-[13px] text-dim">{x.reasons.join(". ")}.</span></li>)}</ul> : <Empty>No decision has been recorded yet.</Empty>}<p className="mt-2 text-[13px] text-faint">A line is added when the answer or its reasons change.</p></Panel></div>;
}

function Evidence() {
  const { data: d, error } = useApi("/api/signals/evidence", 60000);
  if (!d) return <Wait error={error} />;
  const all = Object.entries(d.families) as [string, Any][], real = all.filter(([, v]) => v.proof !== "CONTROL").sort((a, b) => b[1].walk_forward.mean_r - a[1].walk_forward.mean_r), ctl = all.filter(([, v]) => v.proof === "CONTROL"), pass = real.filter(([, v]) => v.proof === "VALIDATED").length, up = real.filter(([, v]) => v.walk_forward.mean_r > 0).length;
  const Row = ([k, v]: [string, Any]) => { const [f, m] = k.split("|"), s = v.walk_forward, w = v.forward, [t, kind] = PROOF[v.proof]; return <More key={k} head={<span className="block"><span className="flex flex-wrap items-center gap-2"><b className="font-semibold">{words(f)}</b><span className="text-[13px] text-dim">{m === "SCALP" ? "Scalp" : "Intraday"}</span><Tag kind={kind}>{t}</Tag><span className={`num ml-auto text-[14px] ${tone(s.mean_r)}`}>{signed(s.mean_r, 3, "R")}</span></span><span className="mt-0.5 block text-[13px] text-dim">{s.n.toLocaleString()} trades, 90% range {signed(s.mean_r_lo, 2)} to {signed(s.mean_r_hi, 2, "R")}. Live so far: {w.n} of {w.needed}</span></span>}>
    <p className="text-[13px] text-dim">{v.note}.</p><div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="Winning trades" value={pct(s.win_rate)} /><Stat label="Before costs" value={signed(s.gross_r, 3, "R")} /><Stat label="Costs" value={`${s.cost_r.toFixed(3)}R`} /><Stat label="Profit factor" value={s.profit_factor?.toFixed(2) ?? "n/a"} /><Stat label="Net result" value={pct(s.total_return)} sub="risking 0.25% a trade" /><Stat label="Worst fall" value={pct(s.max_drawdown)} /><Stat label="Costs it could bear" value={s.breakeven_cost_bps > 0 ? `${(s.breakeven_cost_bps / 100).toFixed(3)}%` : "None"} sub="real round trip about 0.14%" /><Stat label="One minute late" value={signed(s.one_minute_late, 3, "R")} /></div>
    <div className="mt-3 grid gap-3 sm:grid-cols-2"><ul className="space-y-1 text-[13px]">{Object.entries(v.gates).map(([g, ok]) => <li key={g} className="flex gap-2"><span className={ok ? "text-up" : "text-dn"}>{ok ? "Pass" : "Fail"}</span><span className="text-dim">{GATE[g] || g}</span></li>)}</ul><div className="scrollx"><table className="text-[13px]"><thead><tr><th>Year</th><th>Trades</th><th>Mean</th></tr></thead><tbody>{Object.entries(v.by_year || {}).map(([y, x]: Any) => <tr key={y}><td>{y}</td><td className="num">{x.n}</td><td className={`num ${tone(x.mean_r)}`}>{signed(x.mean_r, 3, "R")}</td></tr>)}</tbody></table></div></div>
    <p className="mt-3 text-[13px] text-dim">Live paper record: {w.n ? `${w.n} finished, ${signed(w.mean_r, 2, "R")} on average, ${w.missed} missed entries.` : "nothing finished yet."} It says nothing until {w.needed} trades have finished.</p></More>; };
  return <div className="space-y-3"><Panel title="Does any of this make money?"><p className="text-[15px]">{pass ? `${pass} setup types have passed both tests.` : up ? `Not proven. ${up} of ${real.length} setup types made money in the past, none beyond doubt.` : `No. All ${real.length} setup types lost money after costs in 2022 to 2025.`}</p><p className="mt-2 text-[14px] text-dim">Results are in R, the amount risked per trade. &minus;0.20R means losing a fifth of the risk on an average trade. Entering at random did about as badly, which means most of these rules add little, and trading costs decide the result.</p></Panel>
    <Panel title="Setups, best first">{real.map(Row)}</Panel><Panel title="Controls, for comparison">{ctl.map(Row)}</Panel>
    <Panel title="How it was tested"><p className="text-[13px] text-dim">{d.data}. Each half-year used only settings chosen on earlier data. {d.trials} configurations count towards the correction for luck, including {d.trials - d.new_trials} older ones. Every fill pays a 0.05% fee and 0.02% slippage, plus real funding. 2026 was left out because it had already been used once. Live recording since {time(d.since)} is the only new test.</p></Panel></div>;
}

const FIELDS: [string, string, string, number, number, number][] = [["equity", "Account", "$", 10, 1e7, 100], ["leverage", "Leverage", "x", 1, 125, 1], ["stop_pct", "Stop distance", "%", 0.05, 20, 0.05], ["reward", "Target, in stops", "", 0.5, 10, 0.5], ["trades", "Trades a day", "", 1, 50, 1], ["share", "Share of account used", "%", 1, 100, 5]];
function WhatIf({ symbol }: { symbol: string }) {
  const [v, set] = useState<Any>({ equity: "1000", leverage: "50", stop_pct: "0.5", reward: "2", trades: "5", share: "100" }), [q, setQ] = useState("");
  useEffect(() => { const t = setTimeout(() => setQ(new URLSearchParams({ ...v, share: String(+v.share / 100) }).toString()), 400); return () => clearTimeout(t); }, [v]);
  const { data: d, error } = useApi(q ? `/api/signals/stress?symbol=${symbol}&${q}` : null), one = (p: number) => p === 0 ? "None in 8,000 tries" : p < 0.001 ? `1 in ${Math.round(1 / p).toLocaleString()}` : pct(p);
  return <div className="space-y-3"><Panel title="High-leverage what-if"><p className="text-[14px] text-dim">A calculator, not a setting. The bot stays capped at 3x and nothing here can place an order. It enters at random times in the last 30 days of {coin(symbol)} prices, because no setup has shown it can make money.</p>
    <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3">{FIELDS.map(([k, t, u, lo, hi, st]) => <label key={k} className="block text-[13px] text-dim">{t}{u && ` (${u})`}<input type="number" inputMode="decimal" min={lo} max={hi} step={st} value={v[k]} onChange={(e) => set({ ...v, [k]: e.target.value })} className="num mt-1 h-11 w-full rounded-lg border border-line bg-void px-3 text-[16px] text-ink" /></label>)}</div>{error && <p role="alert" className="mt-3 text-[14px] text-dn">{error}</p>}</Panel>
    {d && <><Panel title={`What ${d.leverage}x does to one day`}><div data-testid="stress" className="grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="Doubles that day" value={<span className="text-[16px]">{one(d.chance_double)}</span>} /><Stat label="Loses half or more" value={pct(d.chance_lose_half, 0)} tone="text-dn" /><Stat label="Loses 90% or more" value={pct(d.chance_lose_90, 0)} tone="text-dn" /><Stat label="Liquidated at least once" value={pct(d.chance_liquidated, 0)} tone={d.chance_liquidated > 0 ? "text-dn" : ""} /><Stat label="Typical end of day" value={usd(d.median_end, 0)} sub={`from ${usd(+v.equity, 0)}`} /><Stat label="Bad day (1 in 10)" value={usd(d.p10_end, 0)} /><Stat label="Good day (1 in 10)" value={usd(d.p90_end, 0)} /><Stat label="Doubles 7 days running" value={<span className="text-[16px]">{d.chance_double_week < 1e-9 ? "Practically never" : `1 in ${Math.round(1 / d.chance_double_week).toLocaleString()}`}</span>} /></div></Panel>
      <Panel title="One trade"><div className="grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="Position size" value={usd(d.notional, 0)} sub={`margin ${usd(d.margin, 0)}`} /><Stat label="Liquidation" value={`${d.liquidation_pct.toFixed(2)}% away`} sub={d.stop_works ? "beyond the stop" : <span className="text-dn">before the stop, so the stop is useless</span>} /><Stat label="Costs" value={usd(d.cost_usd)} sub={`${d.cost_pct_of_margin.toFixed(1)}% of the margin, win or lose`} /><Stat label="Loss at the stop" value={usd(-d.loss_at_stop_usd)} tone="text-dn" /><Stat label="Gain at the target" value={usd(d.gain_at_target_usd)} tone={tone(d.gain_at_target_usd)} /><Stat label="Win rate needed" value={pct(d.win_rate_needed, 0)} sub={`random entries reached the target ${pct(d.win_rate_random, 0)} of the time`} /><Stat label="Move needed to double" value={`${d.move_needed_pct.toFixed(2)}%`} sub="all captured, every day" /></div>
        <p className="mt-3 text-[13px] text-faint">Longest hold {d.hold_min} minutes, {d.days_of_prices} days of prices, 6,000 random entries. Liquidation uses a flat 0.5% maintenance margin; real exchanges use tiers and add a liquidation fee. Gaps through a stop would make losses worse than shown.</p></Panel></>}</div>;
}

export function Signals({ symbol, setSymbol }: { symbol: string; setSymbol: (s: string) => void }) {
  const { data: d, error } = useApi("/api/signals", 1500), [tab, setTab] = useState("now"), [rid, setRid] = useState(""), stop = useCallback(() => setRid(""), []);
  if (!d) return <Wait error={error} />;
  if (!d.available) return <Panel title="Signals are not available"><Empty>{d.why}.</Empty></Panel>;
  return <div className="space-y-3">{error && <div role="alert" className="panel border-warn/50 p-3 text-[14px] text-warn">This screen has stopped updating: {error}. What you see may be old.</div>}
    <Seg label="Signals section" value={tab} onChange={setTab} options={[["now", "Now"], ["journal", "Journal"], ["evidence", "Evidence"], ["whatif", "50x what-if"]]} />
    {tab === "now" ? <Desk d={d} symbol={symbol} setSymbol={setSymbol} replay={setRid} /> : tab === "journal" ? <Journal replay={setRid} /> : tab === "evidence" ? <Evidence /> : <WhatIf symbol={symbol} />}
    {rid && <Replay key={rid} id={rid} close={stop} />}</div>;
}
