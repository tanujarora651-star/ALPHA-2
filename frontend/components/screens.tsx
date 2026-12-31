"use client";
import { useState } from "react";
import { Any, coin, pct, post, px, signed, time, usd, useApi, words } from "@/lib/api";
import { Btn, Empty, Lines, More, Panel, regimeKind, Seg, Spark, Stat, Tag, tone, verdictKind, Wait } from "./ui";
import { Core } from "./core";
import { ACTIVE, STATE } from "./chart";

export type P = { state: Any; setState: (s: Any) => void; log: Any[]; symbol: string; setSymbol: (s: string) => void; go: (t: string) => void };
const Side = ({ s }: { s: number }) => <Tag kind={s > 0 ? "good" : "bad"}>{s > 0 ? "Long" : "Short"}</Tag>;
const Picker = ({ state, symbol, setSymbol }: P) => <Seg label="Market" value={symbol} onChange={setSymbol} options={state.markets.map((x: Any) => x.symbol).sort().map((s: string) => [s, coin(s)])} />;

export function Controls({ state, setState }: P) {
  const [ask, setAsk] = useState(false), [msg, setMsg] = useState(""), [busy, setBusy] = useState(false);
  const act = (action: string) => { setBusy(true); post("/api/control", { action }).then((s) => { setState(s); setMsg(""); }, (e) => setMsg(e.message)).finally(() => { setBusy(false); setAsk(false); }); };
  return <div className="space-y-2">
    <div className="flex flex-wrap gap-2">
      {state.killed ? <Btn onClick={() => act("reset")} disabled={busy}>Clear emergency stop</Btn>
        : state.running ? <Btn onClick={() => act("pause")} disabled={busy}>Pause entries</Btn> : <Btn kind="primary" onClick={() => act("start")} disabled={busy}>Start</Btn>}
      {!state.killed && !ask && <Btn kind="danger" onClick={() => setAsk(true)}>Emergency stop</Btn>}
      {ask && <><Btn kind="danger" onClick={() => act("kill")} disabled={busy}>Close everything now</Btn><Btn onClick={() => setAsk(false)}>Cancel</Btn></>}
    </div>
    <p className="text-[13px] text-dim">{msg || (ask ? "Closes every paper position at market, cancels all orders and locks entries until you clear it." : state.killed ? "Entries are locked. Clearing the stop does not restart the bot." : state.running ? "Pausing stops new entries. Open positions keep their stops and targets." : "Paused. Open positions keep their stops and targets.")}</p>
  </div>;
}

function Why({ state }: { state: Any }) {
  if (state.strategies.VALIDATED) return null;
  return <Panel title="Why the main account is not trading"><p className="max-w-[68ch] text-[14px] text-dim">No strategy has passed every validation test, so the main account stays in cash. {state.strategies.EXPERIMENTAL} experimental strategies trade a separate challenger account with simulated money to collect evidence.</p></Panel>;
}

function Now({ state, setSymbol, go }: P) {
  const { data, error } = useApi("/api/setups/all", 15000), on = data?.filter((x: Any) => ACTIVE.includes(x.state)), next = data?.length ? Math.min(...data.map((x: Any) => x.next_check)) : 0;
  return <Panel title="Trade setups right now" right={next ? <span className="text-[13px] text-dim">Next check {time(next)}</span> : undefined}>{!data ? <Empty>{error || "Loading setups"}</Empty> : !on.length ? <Empty>No strategy has an active signal. Open a market&apos;s chart to see which conditions are missing.</Empty> : <div className="scrollx"><table><thead><tr><th>Market</th><th>Side</th><th>Strategy</th><th>Status</th><th>Entry</th><th>Now</th><th>Stop</th><th>Next target</th></tr></thead><tbody>{on.map((x: Any) => { const m = state.markets.find((k: Any) => k.symbol === x.symbol), r = ((m.price - x.entry) * x.side) / Math.abs(x.entry - x.first_stop); return <tr key={x.symbol + x.strategy}><td><button className="min-h-8 font-semibold underline decoration-line underline-offset-4 hover:decoration-cy" onClick={() => { setSymbol(x.symbol); go("charts"); }}>{coin(x.symbol)}</button></td><td><Side s={x.side} /></td><td>{words(x.strategy)}</td><td><Tag kind={STATE[x.state][1]}>{STATE[x.state][0]}</Tag></td><td className="num">{px(x.entry)}</td><td className="num">{px(m.price)} <span className={tone(r)}>{signed(r, 2, "R")}</span></td><td className="num text-dn">{px(x.stop)}</td><td className="num text-up">{px(x.tps[Math.min(x.hit, x.tps.length - 1)])}</td></tr>; })}</tbody></table></div>}
    {!state.strategies.VALIDATED && <p className="mt-2 text-[13px] text-faint">All of these come from unproven strategies. R is the move so far compared with the distance from entry to the first stop. Press a market to see it on the chart. &quot;Not traded&quot; means the bot holds no position in it.</p>}</Panel>;
}

export function Command(p: P) {
  const { state, log, go, setSymbol } = p, b = state.books.main, c = state.books.challenger;
  return <div className="space-y-3">
    <Now {...p} />
    <div className="grid gap-3 lg:grid-cols-[1.25fr_1fr]">
      <Panel><Core state={state} log={log} /></Panel>
      <Panel title="Main paper account">
        <div className="num text-[32px] leading-10 font-medium">{usd(b.equity)}</div>
        <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
          <Stat label="Available" value={usd(b.equity - b.exposure / state.limits.max_leverage, 0)} /><Stat label="Today" value={signed(b.day_pnl)} tone={tone(b.day_pnl)} /><Stat label="This week" value={signed(b.week_pnl)} tone={tone(b.week_pnl)} />
          <Stat label="Open trades" value={b.positions.length} /><Stat label="Drawdown" value={pct(b.drawdown, 2)} /><Stat label="Risk status" value={b.blocks.length ? "Blocked" : "Clear"} tone={b.blocks.length ? "text-warn" : "text-up"} />
        </div>
        {b.blocks.map((x: string) => <p key={x} className="mt-2 text-[13px] text-warn">{x}</p>)}
        <div className="mt-4 border-t border-line pt-3 text-[14px] text-dim">Challenger account: <span className="num text-ink">{usd(c.equity)}</span>, {c.positions.length} open, {c.closed} closed</div>
        <div className="mt-4"><Controls {...p} /></div>
      </Panel>
    </div>
    <Why state={state} />
    <Panel title="Markets, cheapest to trade first"><div className="scrollx"><table><thead><tr><th>Market</th><th>Price</th><th>24h</th><th>Last day</th><th>Regime 1h</th><th>Regime 4h</th><th>Spread</th><th>Volatility rank</th><th>Cost per trade</th></tr></thead>
      <tbody>{state.markets.map((m: Any) => <tr key={m.symbol}><td><button className="min-h-8 font-semibold underline decoration-line underline-offset-4 hover:decoration-cy" onClick={() => { setSymbol(m.symbol); go("charts"); }}>{coin(m.symbol)}</button>{!m.quality.ok && <div className="text-[12px] text-warn">{m.quality.issue}</div>}</td><td className="num">{px(m.price)}</td><td className={`num ${tone(m.change_24h)}`}>{signed(m.change_24h * 100, 2, "%")}</td><td><Spark data={m.spark} /></td><td><Tag kind={regimeKind(m.regime)}>{words(m.regime)}</Tag></td><td><Tag kind={regimeKind(m.regime_4h)}>{words(m.regime_4h)}</Tag></td><td className="num">{m.quote_assumed ? "n/a" : `${m.spread_bps.toFixed(2)} bps`}</td><td className="num">{pct(m.vol_rank, 0)}</td><td className="num">{m.cost_r.toFixed(3)}R</td></tr>)}</tbody></table></div>
      <p className="mt-2 text-[13px] text-faint">Cost per trade is fees and slippage as a share of the amount risked on a 4h setup.</p></Panel>
  </div>;
}

export function Decision({ d }: { d: Any }) {
  const b = d.body, r = b.review;
  return <More head={<span className="block"><span className="flex flex-wrap items-center gap-2"><Tag kind={verdictKind(d.verdict)}>{d.verdict}</Tag><b className="font-semibold">{d.side > 0 ? "Long" : "Short"} {coin(d.symbol)}</b><span className="text-dim">{words(d.strategy)}, {b.timeframe}</span><span className="num text-[13px] text-faint">{time(d.ts)}</span><Tag>{d.book}</Tag></span><span className="mt-1 block text-[14px] text-dim">{d.reason}</span></span>}>
    <div className="grid gap-x-6 gap-y-3 sm:grid-cols-4"><Stat label="Entry" value={px(b.entry)} /><Stat label="Stop" value={px(b.stop)} /><Stat label="Targets" value={<span className="text-[15px]">{b.targets.map(px).join(" / ")}</span>} /><Stat label="Size" value={b.risk.qty || "none"} sub={usd(b.risk.notional)} />
      <Stat label="At risk" value={usd(b.risk.risk_usd)} /><Stat label="Margin" value={usd(b.risk.margin)} sub={`leverage ${b.risk.leverage.toFixed(2)}x`} /><Stat label="Expected value" value={signed(b.ev.mean_r, 3, "R")} sub={`90% range ${signed(b.ev.lower_r)} to ${signed(b.ev.upper_r)}`} /><Stat label="Win rate" value={pct(b.ev.win_rate)} sub={`${pct(b.ev.win_lo, 0)} to ${pct(b.ev.win_hi, 0)}, ${b.ev.sample} past trades`} />
      <Stat label="Net reward to risk" value={<span className="text-[15px]">{b.net_rr.map((x: number) => x.toFixed(1)).join(" / ")}</span>} /><Stat label="Trading cost" value={`${b.ev.cost_r.toFixed(3)}R`} /><Stat label="Longest hold" value={`${b.max_hold_hours}h`} /><Stat label="Regime" value={<span className="text-[15px]">{words(b.regime)}</span>} /></div>
    <div className="mt-4 grid gap-4 text-[14px] sm:grid-cols-2"><div><h3 className="font-semibold">Case against the trade</h3>{[...r.fatal, ...r.caution].length ? <ul className="mt-1 space-y-1 text-dim">{r.fatal.map((x: string) => <li key={x}><span className="text-dn">Fatal: </span>{x}</li>)}{r.caution.map((x: string) => <li key={x}><span className="text-warn">Caution: </span>{x}</li>)}</ul> : <Empty>None of the {r.checks} checks objected.</Empty>}</div><div><h3 className="font-semibold">Risk engine</h3>{b.risk.reasons.length ? <ul className="mt-1 space-y-1 text-dim">{b.risk.reasons.map((x: string) => <li key={x}>{x}</li>)}</ul> : <Empty>Approved within all limits.</Empty>}</div></div>
  </More>;
}

export function Bot(p: P) {
  const { state, log } = p, [f, setF] = useState("");
  const { data, error } = useApi(`/api/decisions?limit=80${f ? `&book=${f}` : ""}`, 8000);
  return <div className="space-y-3">
    <div className="grid gap-3 lg:grid-cols-2">
      <Panel title="Bot control"><Controls {...p} /><div className="mt-4 grid grid-cols-3 gap-3"><Stat label="Mode" value={words(state.mode.toLowerCase())} /><Stat label="Markets" value={state.markets.length} /><Stat label="Setups seen" value={state.counts.candidates} /><Stat label="Approved" value={state.counts.approved} /><Stat label="Waiting" value={state.pending.length} /><Stat label="Rejected" value={state.counts.rejected} /></div><p className="mt-2 text-[13px] text-faint">Counts since this process started. Each setup is judged once per account.</p></Panel>
      <Panel title="Activity"><ul className="max-h-64 space-y-1.5 overflow-y-auto text-[14px]">{log.slice(0, 60).map((e, i) => <li key={e.wall + "-" + i} className="flex gap-3"><span className="num shrink-0 text-[12px] leading-6 text-faint">{time(e.ts)}</span><span className={e.kind === "incident" ? "text-warn" : "text-dim"}>{e.text}</span></li>)}</ul></Panel>
    </div>
    <Panel title="Decisions" right={<div className="w-64"><Seg label="Account" value={f} onChange={setF} options={[["", "All"], ["main", "Main"], ["challenger", "Challenger"]]} /></div>}>{!data ? <Empty>{error || "Loading"}</Empty> : data.length ? data.map((d: Any) => <Decision key={d.id} d={d} />) : <Empty>No setup has appeared yet. The strategies in use act on 4-hour closes, so hours without a signal are normal.</Empty>}</Panel>
  </div>;
}

function Orders({ id }: { id: string }) {
  const { data } = useApi(`/api/trades/${id}/orders`);
  return <div className="scrollx mt-3"><table><thead><tr><th>Order</th><th>Type</th><th>Qty</th><th>Price</th><th>Filled at</th><th>State history</th></tr></thead><tbody>{data?.map((o: Any) => <tr key={o.cid}><td>{o.role}</td><td className="text-dim">{words(o.type.toLowerCase())}</td><td className="num">{o.qty}</td><td className="num">{o.price ? px(o.price) : "market"}</td><td className="num">{o.avg ? px(o.avg) : ""}</td><td className="text-[13px] text-dim">{["NEW", ...o.events.map((e: Any) => e.new)].join(", ").toLowerCase()}</td></tr>)}</tbody></table></div>;
}

export function Positions({ state }: P) {
  const { data } = useApi("/api/trades", 10000);
  return <div className="space-y-3">
    {["main", "challenger"].map((k) => { const b = state.books[k]; return <Panel key={k} title={k === "main" ? "Main account" : "Challenger account"} right={<span className="num text-[14px] text-dim">{usd(b.equity)}</span>}>
      {b.positions.length ? b.positions.map((t: Any) => <More key={t.id} head={<span className="block"><span className="flex flex-wrap items-center gap-2"><Side s={t.side} /><b>{coin(t.symbol)}</b><span className="text-dim">{words(t.strategy)}</span><span className={`num ml-auto font-medium ${tone(t.upnl)}`}>{signed(t.upnl)} ({signed(t.r, 2, "R")})</span></span>
        <span className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-6"><Stat label="Entry" value={px(t.entry)} /><Stat label="Now" value={px(t.mark)} /><Stat label="Stop" value={px(t.stop)} sub={t.stop_verified ? "resting on exchange" : <span className="text-dn">not confirmed</span>} /><Stat label="Size" value={t.qty} sub={usd(t.notional, 0)} /><Stat label="Margin" value={usd(t.margin, 0)} sub={`at ${state.limits.max_leverage}x`} /><Stat label="Est. liquidation" value={px(t.liquidation)} /></span></span>}>
        <p className="text-[14px] text-dim">Targets: {t.tps?.map((x: Any, i: number) => `TP${i + 1} ${px(x.price)}${x.filled ? " (filled)" : ""}`).join(", ")}. Closes by {time(t.expires)} at the latest. Most it was allowed to lose: {usd(t.max_risk_usd)}.</p>
        {t.log?.length > 0 && <ul className="mt-2 text-[14px] text-dim">{t.log.map((l: Any, i: number) => <li key={i}><span className="num text-faint">{time(l.ts)}</span> {l.note}</li>)}</ul>}<Orders id={t.id} /></More>) : <Empty>{k === "main" ? "In cash. Nothing has passed validation." : "No open positions."}</Empty>}</Panel>; })}
    <Panel title="Trade journal">{data?.length ? data.map((t: Any) => <More key={t.book + t.id} head={<span className="flex flex-wrap items-center gap-x-3 gap-y-1"><Side s={t.side} /><b>{coin(t.symbol)}</b><span className="text-dim">{words(t.strategy)}</span><span className="num text-[13px] text-faint">{time(t.closed)}</span><Tag>{t.book}</Tag><span className={`num ml-auto ${tone(t.net)}`}>{signed(t.net)} ({signed(t.net_r, 2, "R")})</span></span>}>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-6"><Stat label="Entry" value={px(t.entry)} /><Stat label="Average exit" value={px(t.exit_price)} /><Stat label="Before costs" value={signed(t.gross)} /><Stat label="Fees" value={usd(t.fees)} /><Stat label="Funding" value={usd(t.funding)} /><Stat label="Exit" value={<span className="text-[15px]">{words(t.reason)}</span>} /></div><Orders id={t.id} /></More>) : <Empty>No trade has closed yet.</Empty>}</Panel>
  </div>;
}

export function Engines(p: P) {
  const { data, error } = useApi(`/api/engines?symbol=${p.symbol}`, 10000);
  return <div className="space-y-3"><Picker {...p} />{!data ? <Wait error={error} /> : <>
    <Panel title="Combined reading"><div className="grid grid-cols-2 gap-3 sm:grid-cols-3"><Stat label="Weighted direction" value={data.active_weight ? signed(data.verdict) : "none"} sub={data.active_weight ? "−1 bearish to +1 bullish" : "the only proven engine has no data"} /><Stat label="Disagreement" value={data.disagreement.toFixed(2)} sub="spread of all scores" /></div>
      <p className="mt-3 max-w-[70ch] text-[14px] text-dim">An engine gets weight only if its score had a reliable positive link with the next 24 hours of returns in 2022 to 2025. Engines at 0% are shown for information. This reading never places a trade.</p></Panel>
    <Panel title="Analysts">{data.analysts.map((e: Any) => <div key={e.id} className="grid gap-x-6 gap-y-2 border-b border-line py-3 last:border-0 sm:grid-cols-[210px_1fr]"><div><div className="font-semibold">{e.name}</div><div className="num text-[14px]"><span className={tone(e.score)}>{e.score == null ? "no data" : signed(e.score)}</span><span className="text-faint"> weight {pct(e.weight, 0)}</span></div>
      <div className="relative mt-2 h-1.5 rounded bg-raise" aria-hidden><i className="absolute inset-y-0 left-1/2 w-px bg-faint" />{e.score != null && <i className={`absolute inset-y-0 rounded ${e.score > 0 ? "bg-up" : "bg-dn"}`} style={e.score > 0 ? { left: "50%", width: `${e.score * 50}%` } : { right: "50%", width: `${-e.score * 50}%` }} />}</div></div>
      <div className="text-[14px] text-dim"><ul>{e.evidence.map((x: string) => <li key={x}>{x}</li>)}</ul><div className="mt-1 text-[13px] text-faint">Past link with 24h returns: {signed(e.ic, 3)} (t {signed(e.ic_t, 1)})</div></div></div>)}</Panel>
    <Panel title="Operations">{data.operations.map((e: Any) => <div key={e.id} className="grid gap-x-6 gap-y-1 border-b border-line py-3 last:border-0 sm:grid-cols-[210px_1fr]"><div><div className="font-semibold">{e.name}</div><div className="text-[14px] text-cy">{words(e.state)}</div></div><ul className="text-[14px] text-dim">{e.evidence.map((x: string) => <li key={x}>{x}</li>)}</ul></div>)}</Panel></>}</div>;
}

const span = (m: number) => m < 60 ? `${m} min` : m < 1440 ? `${m / 60} h` : "24 h";
export function Oracle(p: P) {
  const { data, error } = useApi(`/api/oracle?symbol=${p.symbol}`, 15000);
  if (!data) return <div className="space-y-3"><Picker {...p} /><Wait error={error} /></div>;
  const w = Math.max(...data.horizons.map((h: Any) => Math.max(h.quantiles["0.95"] / h.price - 1, 1 - h.quantiles["0.05"] / h.price)));
  const X = (v: number) => 50 + ((v / data.price - 1) / w) * 48;
  return <div className="space-y-3"><Picker {...p} />
    {data.ood.length > 0 && <Panel><p className="text-warn">Conditions are outside the training range ({data.ood.join(", ")}). Treat these ranges with extra doubt.</p></Panel>}
    <Panel title={`Expected ranges for ${coin(data.symbol)} from ${px(data.price)}`}><div className="space-y-3">{data.horizons.map((h: Any) => { const q = h.quantiles; return <div key={h.minutes} className="grid grid-cols-[56px_1fr] items-center gap-3 sm:grid-cols-[56px_1fr_250px]"><span className="num text-[14px] text-dim">{span(h.minutes)}</span>
      <div className="relative h-6" role="img" aria-label={`80% range ${px(q["0.1"])} to ${px(q["0.9"])}`}><i className="absolute inset-y-0 left-1/2 w-px bg-line" /><i className="absolute top-2.5 h-1 rounded bg-uv/30" style={{ left: `${X(q["0.05"])}%`, width: `${X(q["0.95"]) - X(q["0.05"])}%` }} /><i className="absolute top-1.5 h-3 rounded bg-uv/55" style={{ left: `${X(q["0.1"])}%`, width: `${X(q["0.9"]) - X(q["0.1"])}%` }} /></div>
      <span className="num col-start-2 text-[13px] sm:col-start-3">{px(q["0.1"])} to {px(q["0.9"])}</span></div>; })}</div><p className="mt-3 text-[13px] text-faint">Thick bar: 80% range. Thin bar: 90% range.</p></Panel>
    <Panel title="Chances by horizon"><div className="scrollx"><table><thead><tr><th>Horizon</th><th>Down</th><th>Sideways</th><th>Up</th><th>Sideways means within</th><th>80% range held in test</th><th>Direction skill</th></tr></thead><tbody>{data.horizons.map((h: Any) => { const t = data.tested[h.minutes]; return <tr key={h.minutes} className="num"><td>{span(h.minutes)}</td><td>{pct(h.p_down, 0)}</td><td>{pct(h.p_flat, 0)}</td><td>{pct(h.p_up, 0)}</td><td>±{h.flat_band_pct.toFixed(2)}%</td><td>{pct(t.coverage_80)}</td><td className="text-dim">{signed(t.model_skill_pct, 2, "%")}</td></tr>; })}</tbody></table></div>
      <p className="mt-3 max-w-[72ch] text-[14px] text-dim">The ranges held up on 2025 and 2026 prices they were not fitted on. Direction did not: skill is the improvement over always quoting the historical average, and it is close to zero at every horizon.</p></Panel>
    <div className="grid gap-3 sm:grid-cols-2">{([["Bullish path", data.bull, "above"], ["Bearish path", data.bear, "below"]] as Any).map(([t, s, w]: Any) => <Panel key={t} title={t}><p className="text-[14px] text-dim">Needs a 4h close {w} <b className="num text-ink">{px(s.needs)}</b>. Next extreme in that direction: <b className="num text-ink">{px(s.target)}</b>. Fails if price reaches <b className="num text-ink">{px(s.invalid)}</b>.</p></Panel>)}</div>
    <Panel title="Forecasts checked so far"><ul className="text-[14px] text-dim">{data.calibration.map((x: string) => <li key={x}>{x}</li>)}</ul></Panel></div>;
}

export function Liquidity(p: P) {
  const { data, error } = useApi(`/api/liquidity?symbol=${p.symbol}`, 3000);
  if (!data) return <div className="space-y-3"><Picker {...p} /><Wait error={error} /></div>;
  const mx = Math.max(1e-9, ...data.bids.map((x: Any) => x[1]), ...data.asks.map((x: Any) => x[1])), d = data.derivatives;
  const Row = ({ r, up }: { r: Any; up: boolean }) => <div className="relative grid grid-cols-2 py-0.5 text-[13px]"><i className={`absolute inset-y-px right-0 rounded-sm ${up ? "bg-up/15" : "bg-dn/15"}`} style={{ width: `${(r[1] / mx) * 60}%` }} /><span className={`num ${up ? "text-up" : "text-dn"}`}>{px(r[0])}</span><span className="num relative text-right">{r[1].toLocaleString("en-US", { maximumFractionDigits: 5 })}</span></div>;
  return <div className="space-y-3"><Picker {...p} /><div className="grid gap-3 lg:grid-cols-2">
    <Panel title="Order book, top 10 of 20 levels">{data.bids.length ? <>{data.asks.slice(0, 10).reverse().map((r: Any) => <Row key={r[0]} r={r} up={false} />)}<div className="num my-1 border-y border-line py-1 text-[15px]">{px(data.price)}</div>{data.bids.slice(0, 10).map((r: Any) => <Row key={r[0]} r={r} up />)}</> : <Empty>Recorded data has no order book, so none is shown in replay.</Empty>}</Panel>
    <div className="space-y-3"><Panel title="Where stops probably sit"><div className="grid grid-cols-2 gap-4 text-[14px]">{([["Above price", data.above], ["Below price", data.below]] as Any).map(([t, a]: Any) => <div key={t}><div className="text-[13px] text-faint">{t}</div>{a.length ? a.map((v: number) => <div key={v} className="num">{px(v)} <span className="text-faint">{signed((v / data.price - 1) * 100, 2, "%")}</span></div>) : <span className="text-dim">None in 200 hours</span>}</div>)}</div><p className="mt-3 text-[13px] text-faint">Confirmed 1h swing points. Clustering of stops there is an assumption, not an observation.</p></Panel>
      <Panel title="Derivatives">{d.funding == null && d.crowd_z == null ? <Empty>The connected feed is spot only, so funding, open interest and liquidations are not available.</Empty> : <div className="grid grid-cols-2 gap-3"><Stat label="Funding" value={d.funding == null ? "n/a" : pct(d.funding, 4)} sub={`z ${signed(d.funding_z, 1)}`} /><Stat label="Open interest, 6h" value={d.oi_change_6h == null ? "n/a" : signed(d.oi_change_6h * 100, 2, "%")} /><Stat label="Account long/short" value={`z ${signed(d.crowd_z, 1)}`} /><Stat label="Top trader position" value={`z ${signed(d.top_z, 1)}`} /></div>}
        {data.liquidations.length > 0 && <ul className="mt-3 text-[14px]">{data.liquidations.slice(-8).reverse().map((l: Any, i: number) => <li key={i} className="num">{time(l.ts)} {l.side} liquidated {usd(l.usd, 0)} at {px(l.price)}</li>)}</ul>}</Panel></div></div></div>;
}

export function Strategies() {
  const { data, error } = useApi("/api/strategies"), [f, setF] = useState("ALL");
  if (!data) return <Wait error={error} />;
  const rows = Object.entries<Any>(data.families).filter(([, v]) => f === "ALL" || v.status === f).sort((a, b) => b[1].walk_forward.mean_r - a[1].walk_forward.mean_r);
  return <div className="space-y-3">
    <Panel title="Verdict"><p className="max-w-[72ch] text-[14px] text-dim">{data.trials} configurations were tested on four markets. The rules for passing were fixed before the first test, and 2026 was kept aside and read once. <b className="text-ink">{Object.values<Any>(data.families).filter((v) => v.status === "VALIDATED").length} passed.</b> Results are in R, the amount risked per trade, after fees, slippage and funding.</p></Panel>
    <Seg label="Status" value={f} onChange={setF} options={[["ALL", "All"], ["VALIDATED", "Validated"], ["EXPERIMENTAL", "Experimental"], ["RETIRED", "Retired"], ["CONTROL", "Control"]]} />
    <Panel>{rows.length ? rows.map(([k, v]) => { const w = v.walk_forward, h = v.holdout; return <More key={k} head={<span className="block"><span className="flex flex-wrap items-center gap-2"><b>{words(k)}</b><Tag kind={verdictKind(v.status)}>{words(v.status.toLowerCase())}</Tag><span className="text-[13px] text-faint">{v.category}</span></span><span className="mt-1 grid grid-cols-2 gap-x-6 text-[14px] text-dim sm:grid-cols-4"><span>2022-25 <span className={`num ${tone(w.mean_r)}`}>{signed(w.mean_r, 3, "R")}</span></span><span>2026 <span className={`num ${tone(h.mean_r)}`}>{signed(h.mean_r, 3, "R")}</span></span><span>Win rate <span className="num">{pct(w.win_rate, 0)}</span></span><span>Trades <span className="num">{w.n + h.n}</span></span></span></span>}>
      <p className="text-[14px] text-dim">{v.note}. Settings in use: <span className="num">{Array.isArray(v.frozen_config) ? v.frozen_config.join(", ") : v.frozen_config}</span></p>
      <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="90% range" value={<span className="text-[15px]">{signed(w.mean_r_lo)} to {signed(w.mean_r_hi)}</span>} /><Stat label="Profit factor" value={w.profit_factor?.toFixed(2)} /><Stat label="Sharpe / Sortino" value={`${w.sharpe.toFixed(2)} / ${w.sortino?.toFixed(2)}`} /><Stat label="Max drawdown" value={pct(w.max_drawdown)} sub={`${w.longest_underwater_days} days underwater`} /><Stat label="Before costs" value={signed(w.gross_r, 3, "R")} sub={`costs ${w.cost_r.toFixed(3)}R`} /><Stat label="At 1.5x costs" value={signed(w["mean_r_at_1.5x_cost"], 3, "R")} /><Stat label="Worst 5% average" value={signed(w.tail5_r, 2, "R")} /><Stat label="Hits 5% drawdown" value={pct(w.risk_of_ruin_500, 0)} sub="chance within 500 trades" /></div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2"><div><h3 className="mb-2 text-[14px] font-semibold">Equity at 0.25% risk, 2022 to 2025</h3><Lines height={140} base={1} series={[{ name: "Equity", color: "#0ea5c6", pts: v.equity.map(([d, y]: Any) => [Date.parse(d), y]) }]} fmtX={(x) => new Date(x).toLocaleDateString([], { month: "short", year: "numeric" })} fmtY={(y) => signed((y - 1) * 100, 1, "%")} /></div>
        <div className="text-[14px]"><h3 className="mb-1 font-semibold">Tests</h3><ul className="grid grid-cols-2 gap-x-4">{Object.entries<Any>(v.gates).map(([g, ok]) => <li key={g} className={ok ? "text-up" : "text-dn"}>{ok ? "✓" : "✗"} <span className="text-dim">{words(g)}</span></li>)}</ul><h3 className="mt-3 mb-1 font-semibold">By regime</h3><ul className="grid grid-cols-2 gap-x-4 text-dim">{Object.entries<Any>(v.by_regime).map(([g, x]) => <li key={g}>{words(g)} <span className={`num ${tone(x.mean_r)}`}>{signed(x.mean_r)}</span> <span className="num text-faint">({x.n})</span></li>)}</ul></div></div></More>; }) : <Empty>None.</Empty>}</Panel>
    <Panel title="Machine-learning challenger"><p className="max-w-[72ch] text-[14px] text-dim">Gradient-boosted trees retrained before each half-year. Average rank correlation with the next 24 hours was <span className="num text-ink">{signed(data.ml.mean_ic, 3)}</span> on 2022 to 2025. That looked useful, but the trades it produced lost money in 2026, so it is retired.</p></Panel>
  </div>;
}

export function Performance({ state }: P) {
  const { data } = useApi("/api/equity", 20000), { data: tr } = useApi("/api/trades", 20000);
  return <div className="space-y-3"><Panel title="Paper equity since start">{data ? <Lines base={state.books.main.initial} series={[{ name: "Main", color: "#0ea5c6", pts: data.main }, { name: "Challenger", color: "#8b5cf6", pts: data.challenger }]} fmtX={time} fmtY={(y) => usd(y, 0)} /> : <Empty>Loading</Empty>}</Panel>
    {["main", "challenger"].map((k) => { const b = state.books[k], t = (tr || []).filter((x: Any) => x.book === k), s = (f: string) => t.reduce((a: number, x: Any) => a + (x[f] || 0), 0); return <Panel key={k} title={words(k)}><div className="grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="Net result" value={signed(b.equity - b.initial)} tone={tone(b.equity - b.initial)} /><Stat label="Closed trades" value={b.closed} /><Stat label="Win rate" value={b.closed ? pct(b.wins / b.closed, 0) : "n/a"} /><Stat label="Average result" value={signed(b.mean_r, 2, b.mean_r == null ? "" : "R")} /><Stat label="Before costs" value={signed(s("gross"))} /><Stat label="Fees" value={usd(s("fees"))} /><Stat label="Funding" value={usd(s("funding"))} /><Stat label="Drawdown now" value={pct(b.drawdown, 2)} /></div>{b.closed > 0 && b.closed < 100 && <p className="mt-3 text-[13px] text-faint">Fewer than 100 trades says little about whether a strategy works.</p>}</Panel>; })}</div>;
}

export function Risk(p: P) {
  const { state, setState, symbol } = p, L = state.limits, C = state.ceilings;
  const [ed, setEd] = useState<Record<string, string>>({}), [msg, setMsg] = useState(""), [lev, setLev] = useState(3), [stop, setStop] = useState("");
  const { data: sz, error: se } = useApi(`/api/sizing?symbol=${symbol}${+stop > 0 ? `&stop_pct=${stop}` : ""}`, 0), { data: lv } = useApi(`/api/leverage?symbol=${symbol}&equity=1000&lev=${lev}&days=30`);
  const N: Any = { risk_per_trade: "Risk per trade", daily_loss: "Daily loss", weekly_loss: "Weekly loss", max_drawdown: "Drawdown suspension", max_leverage: "Leverage", max_positions: "Open positions", max_same_direction: "Same direction", max_total_risk: "Total open risk" };
  const isP = (k: string) => L[k] < 1 && !["max_positions", "max_same_direction", "max_leverage"].includes(k), show = (k: string, v: number) => isP(k) ? `${+(v * 100).toFixed(3)}%` : v;
  const save = () => { const b: Any = {}; for (const [k, v] of Object.entries(ed)) if (v !== "") b[k] = isP(k) ? +v / 100 : +v; post("/api/limits", b).then((s) => { setState(s); setEd({}); setMsg("Saved"); }, (e) => setMsg(e.message)); };
  return <div className="space-y-3">
    <div className="grid gap-3 lg:grid-cols-2">{["main", "challenger"].map((k) => { const b = state.books[k]; return <Panel key={k} title={`${words(k)} account`}><div className="grid grid-cols-3 gap-3"><Stat label="Exposure" value={usd(b.exposure, 0)} sub={`${(b.exposure / b.equity).toFixed(2)}x equity`} /><Stat label="At risk" value={usd(b.open_risk)} sub={pct(b.open_risk / b.equity, 2)} /><Stat label="Losses in a row" value={b.consecutive_losses} /></div>
      <div className="mt-4 space-y-2">{([["Daily", -b.day_pnl / (b.equity - b.day_pnl) / L.daily_loss], ["Weekly", -b.week_pnl / (b.equity - b.week_pnl) / L.weekly_loss], ["Drawdown", -b.drawdown / L.max_drawdown]] as [string, number][]).map(([t, u]) => { const v = Math.max(0, Math.min(1, u)); return <div key={t} className="grid grid-cols-[80px_1fr_90px] items-center gap-3 text-[13px]"><span className="text-dim">{t}</span><div className="h-1.5 rounded bg-raise"><div className={`h-full rounded ${v > 0.7 ? "bg-dn" : "bg-cy"}`} style={{ width: `${v * 100}%` }} /></div><span className="num text-right text-dim">{pct(v, 0)} used</span></div>; })}</div></Panel>; })}</div>
    <Panel title="Limits" right={<Btn onClick={save} disabled={!Object.values(ed).some(Boolean)}>Save</Btn>}><div className="grid gap-x-8 sm:grid-cols-2">{Object.keys(N).map((k) => <label key={k} className="flex items-center justify-between gap-3 border-b border-line py-2 text-[14px]"><span>{N[k]}<span className="block text-[13px] text-faint">now {show(k, L[k])}, ceiling {show(k, C[k])}</span></span><input inputMode="decimal" value={ed[k] ?? ""} onChange={(e) => setEd({ ...ed, [k]: e.target.value })} placeholder={isP(k) ? "%" : "number"} className="num h-10 w-24 rounded-md border border-line bg-void px-2 text-right text-[16px]" /></label>)}</div><p className="mt-2 text-[13px] text-dim">{msg || "You can tighten any limit. The ceilings are fixed in code and cannot be raised from the app."}</p></Panel>
    <Picker {...p} />
    <Panel title={`Smallest account that can trade ${coin(symbol)} safely`} right={<label className="flex items-center gap-2 text-[13px] text-dim">Stop %<input inputMode="decimal" value={stop} placeholder={sz?.stop_pct.toFixed(2)} onChange={(e) => setStop(e.target.value)} className="num h-10 w-20 rounded-md border border-line bg-void px-2 text-right text-[16px]" /></label>}>{!sz ? <Empty>{se || "Loading"}</Empty> : <><div className="scrollx"><table><thead><tr><th>Account</th><th>Result</th><th>Position</th><th>At risk</th><th>Round-trip cost</th></tr></thead><tbody>{sz.rows.map((r: Any) => <tr key={r.equity}><td className="num">{usd(r.equity, 0)}</td><td>{r.ok ? <Tag kind="good">Possible</Tag> : <><Tag kind="bad">Rejected</Tag><div className="mt-1 w-[min(46ch,58vw)] text-[13px] whitespace-normal text-dim">{r.why}</div></>}</td><td className="num">{r.ok ? usd(r.notional) : ""}</td><td className="num">{r.ok ? usd(r.risk) : ""}</td><td className="num">{r.ok ? usd(r.fees) : ""}</td></tr>)}</tbody></table></div><p className="mt-2 text-[13px] text-faint">Minimum order {usd(sz.filters.min_notional, 0)}, step {sz.filters.step} ({sz.filters.source === "exchange" ? "read from the connected exchange" : "assumed, not read from an exchange"}).</p></>}</Panel>
    <Panel title="Leverage simulator"><div className="flex flex-wrap items-center gap-4"><input type="range" min={1} max={50} value={lev} onChange={(e) => setLev(+e.target.value)} aria-label="Leverage" className="h-10 flex-1 accent-cy" /><span className="num w-14 text-[19px]">{lev}x</span>{lv && !lv.allowed && <Tag kind="bad">Above the bot&apos;s limit</Tag>}</div>
      {lv && <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="Wiped out within 30 days" value={pct(lv.wipeout, 0)} tone={lv.wipeout > 0.05 ? "text-dn" : ""} /><Stat label="Ends below $1,000" value={pct(lv.loss_chance, 0)} /><Stat label="Typical end" value={usd(lv.median, 0)} sub={`${usd(lv.p10, 0)} to ${usd(lv.p90, 0)}`} /><Stat label="Liquidated by a move of" value={`${lv.liquidation_move_pct.toFixed(1)}%`} /></div>}<p className="mt-3 text-[13px] text-faint">$1,000 fully committed every day in a random direction, drawn from {lv?.days_sampled} real days of {coin(symbol)}. A stop-free illustration, not how the bot trades.</p></Panel></div>;
}

export function Network({ state }: P) {
  const { data } = useApi("/api/incidents", 10000), { data: st } = useApi("/api/strategies"), f = state.feed;
  return <div className="space-y-3"><Panel title="Sources"><div className="scrollx"><table><thead><tr><th>Provider</th><th>Status</th><th>Delay</th><th>Provides</th></tr></thead><tbody>{f.sources.map((s: Any) => <tr key={s.name}><td>{s.name}{s.error && <div className="max-w-[44ch] text-[13px] whitespace-normal text-warn">{s.error.split("\n")[0]}</div>}</td><td><Tag kind={s.status === "connected" ? "good" : s.status === "unreachable" ? "bad" : "mute"}>{words(s.status)}</Tag></td><td className="num">{s.latency_ms == null ? "" : `${s.latency_ms} ms`}</td><td className="whitespace-normal text-dim">{s.metrics}</td></tr>)}</tbody></table></div>
      {f.kind === "live" && <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4"><Stat label="Last message" value={f.seconds_since_message == null ? "none" : `${f.seconds_since_message}s ago`} /><Stat label="Reconnects" value={f.reconnects} /><Stat label="Clock difference" value={`${f.clock_offset_ms} ms`} /><Stat label="Gap to Coinbase" value={f.divergence_bps.BTCUSDT == null ? "n/a" : signed(f.divergence_bps.BTCUSDT, 1, " bps")} sub="BTC" /></div>}</Panel>
    <Panel title="Data quality"><div className="scrollx"><table><thead><tr><th>Market</th><th>Now</th><th>History</th><th>Missing bars</th><th>Bad prices</th></tr></thead><tbody>{state.markets.map((m: Any) => { const a = st?.data_audit?.[m.symbol]; return <tr key={m.symbol}><td>{coin(m.symbol)}</td><td>{m.quality.ok ? <Tag kind="good">Clean</Tag> : <span className="text-warn">{m.quality.issue}</span>}</td><td className="num text-dim">{a && `${a.start.slice(0, 10)} to ${a.end.slice(0, 10)}`}</td><td className="num">{a?.missing_bars.toLocaleString()}</td><td className="num">{a?.bad_ohlc}</td></tr>; })}</tbody></table></div></Panel>
    <Panel title="Not connected"><p className="max-w-[72ch] text-[14px] text-dim">On-chain data, ETF flows, options, live news and paid providers are not built into this version. Nothing in the app stands in for them.</p></Panel>
    <Panel title="Incidents">{data?.incidents.length ? <ul className="space-y-1.5 text-[14px]">{data.incidents.slice(0, 40).map((i: Any) => <li key={i.id} className="flex gap-3"><span className="num shrink-0 text-[12px] leading-6 text-faint">{time(i.ts)}</span><span className="text-dim"><b className="text-ink">{words(i.kind)}</b> {i.detail}</span></li>)}</ul> : <Empty>None recorded.</Empty>}</Panel>
    <Panel title="Audit log" right={data && <Tag kind={data.audit_intact ? "good" : "bad"}>{data.audit_intact ? "Chain intact" : "Chain broken"}</Tag>}><ul className="max-h-72 space-y-1 overflow-y-auto text-[13px]">{data?.audit.map((a: Any, i: number) => <li key={i} className="flex gap-3"><span className="num shrink-0 text-faint">{time(a.ts)}</span><span className="break-all text-dim">{a.actor}: {a.action} {a.detail}</span></li>)}</ul></Panel></div>;
}

export function Settings({ state, setState }: P) {
  const [msg, setMsg] = useState(""), [perm, setPerm] = useState(typeof Notification === "undefined" ? "unsupported" : Notification.permission);
  const M: [string, string, string][] = [["RESEARCH", "Research", "Reads the market. Judges no setups."], ["OBSERVER", "Observer", "Judges setups and records them. Places nothing."], ["PAPER", "Paper trading", "Trades simulated money at real prices and costs."]];
  return <div className="space-y-3"><Panel title="Operating mode"><div className="space-y-2">{M.map(([k, t, d]) => <button key={k} aria-pressed={state.mode === k} onClick={() => post("/api/mode", { mode: k }).then((s) => { setState(s); setMsg(""); }, (e) => setMsg(e.message))} className={`block min-h-14 w-full rounded-lg border px-4 py-2 text-left ${state.mode === k ? "border-cy" : "border-line hover:bg-raise"}`}><b className="font-semibold">{t}</b><span className="block text-[14px] text-dim">{d}</span></button>)}
      <div className="rounded-lg border border-line px-4 py-2"><b className="font-semibold text-dim">Live trading</b><span className="block text-[14px] text-dim">Not built. No strategy has passed validation, and this version has no code that can send a real order.</span></div></div>{msg && <p className="mt-2 text-[14px] text-dn">{msg}</p>}</Panel>
    <Panel title="Notifications"><p className="mb-3 text-[14px] text-dim">Alerts for trades, incidents and the emergency stop while the app is open or in the background. Alerts to a closed app are not built.</p>{perm === "granted" ? <Tag kind="good">On</Tag> : perm === "default" ? <Btn onClick={() => Notification.requestPermission().then(setPerm)}>Turn on</Btn> : <Tag>{perm === "denied" ? "Blocked in browser settings" : "Not supported here"}</Tag>}</Panel>
    <Panel title="Session"><p className="mb-3 text-[14px] text-dim">Version {state.version}. Exchange keys are not needed or accepted.</p><Btn onClick={() => post("/api/logout").finally(() => location.reload())}>Sign out</Btn></Panel></div>;
}
