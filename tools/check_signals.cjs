/* Uses the signals screen in a real browser and reports what works. Needs playwright.
   node tools/check_signals.cjs PORT PASSWORD OUTPUT-FOLDER [iphone|desktop]
   Point it at a test copy with its own data folder, never the real account. */
const { chromium, devices } = require("playwright");
const [port, pw, out, kind = "iphone"] = process.argv.slice(2);
(async () => {
  const phone = kind === "iphone", b = await chromium.launch(), c = await b.newContext(phone ? devices["iPhone 15 Pro"] : { viewport: { width: 1366, height: 768 }, deviceScaleFactor: 2 }), g = await c.newPage(), ok = {}, errs = [];
  g.on("pageerror", (e) => errs.push(String(e))); g.on("console", (m) => m.type() === "error" && !/401/.test(m.text()) && errs.push(m.text()));
  const shot = (n, full) => g.screenshot({ path: `${out}/${kind}-${n}.png`, fullPage: full }), wide = async (n) => { ok[`${n}: fits the width`] = await g.evaluate(() => document.documentElement.scrollWidth <= innerWidth); };
  const tap = (t) => (phone ? t.tap() : t.click()), btn = (n) => g.getByRole("button", { name: n, exact: true }).first();
  await g.goto(`http://localhost:${port}/`); await g.fill("input[type=password]", pw); await tap(btn("Sign in")); await g.waitForSelector("header h1");
  await tap(g.locator('a[href="#signals"]:visible')); await g.waitForSelector("[data-testid=verdict]"); await g.waitForSelector("[data-testid=sig-chart] canvas"); await g.waitForTimeout(1500);
  ok.verdict = (await g.innerText("[data-testid=verdict]")).replace(/\n/g, " | ");
  await shot("now"); await shot("now-full", true); await wide("now");
  const px = new Set(); for (let i = 0; i < 12; i++) { px.add(await g.innerText("[data-testid=sig-price]")); await g.waitForTimeout(1000); } ok["live prices seen in 12s"] = [...px];
  const ch = g.locator("[data-testid=sig-chart]"); await ch.scrollIntoViewIfNeeded(); let r; const axis = async () => { await ch.evaluate((e) => e.scrollIntoView({ block: "center" })); await g.waitForTimeout(500); r = await ch.boundingBox(); return (await g.screenshot({ clip: { x: r.x, y: r.y + r.height - 26, width: r.width - 90, height: 24 } })).toString("base64"); };
  let a = await axis(); await tap(btn("Zoom in")); let z = await axis(); ok["zoom button"] = a !== z; a = z;
  if (phone) { const s = await c.newCDPSession(g), y = r.y + r.height / 2, t = (type, pts) => s.send("Input.dispatchTouchEvent", { type, touchPoints: pts });
    await t("touchStart", [{ x: r.x + 80, y }]); for (let i = 1; i <= 12; i++) await t("touchMove", [{ x: r.x + 80 + i * 12, y }]); await t("touchEnd", []); z = await axis(); ok["finger drag back in time"] = a !== z; a = z;
    await t("touchStart", [{ x: r.x + 120, y, id: 0 }, { x: r.x + 200, y, id: 1 }]); for (let i = 1; i <= 12; i++) await t("touchMove", [{ x: r.x + 120 - i * 6, y, id: 0 }, { x: r.x + 200 + i * 6, y, id: 1 }]); await t("touchEnd", []); z = await axis(); ok["pinch zoom"] = a !== z; a = z;
    const y0 = await g.evaluate(() => scrollY); await t("touchStart", [{ x: r.x + 150, y }]); for (let i = 1; i <= 12; i++) await t("touchMove", [{ x: r.x + 150, y: y - i * 14 }]); await t("touchEnd", []); await g.waitForTimeout(500); ok["page scrolls from the chart"] = (await g.evaluate(() => scrollY)) !== y0; await ch.scrollIntoViewIfNeeded();
  } else { await g.mouse.move(r.x + 400, r.y + 150); await g.mouse.down(); await g.mouse.move(r.x + 600, r.y + 150, { steps: 6 }); await g.mouse.up(); z = await axis(); ok["mouse drag"] = a !== z; a = z; await g.mouse.move(r.x + 400, r.y + 150); await g.mouse.wheel(0, -300); z = await axis(); ok["wheel zoom"] = a !== z; a = z; }
  await g.waitForTimeout(1500); a = await axis(); await g.waitForTimeout(3500); ok["place kept while prices arrive"] = a === (await axis()); await tap(btn("Latest candles")); ok["back to latest"] = a !== (await axis());
  for (const t of ["1m", "3m", "15m", "1h", "4h"]) { await tap(btn(t)); await g.waitForTimeout(700); ok[`candles ${t}`] = await g.locator("[data-testid=sig-chart] canvas").count() > 0; }
  await tap(btn("Intraday")); for (const s of ["ETH", "SOL", "BNB"]) { await tap(btn(s)); await g.waitForTimeout(1200); ok[s] = (await g.innerText("[data-testid=verdict]")).split("\n").slice(0, 4).join(" | "); }
  await tap(btn("Finished")); await g.waitForTimeout(1500); let n = await g.locator("[data-testid=setup-card]").count(); if (!n) { await tap(btn("Rejected")); await g.waitForTimeout(1500); n = await g.locator("[data-testid=setup-card]").count(); } ok["setup cards"] = n;
  if (n) { await tap(btn("Show on chart")); await g.waitForTimeout(800); ok["drawn on chart"] = await g.innerText("[data-testid=on-chart]"); await tap(g.locator("[data-testid=setup-card] button[aria-expanded]").first()); await shot("card", true); await wide("card"); }
  await tap(btn("Journal")); await g.waitForTimeout(500); if (!(await g.locator("section li > button").count())) await tap(btn("Rejected")); await g.waitForTimeout(1500); await shot("journal", true); await wide("journal"); const row = g.locator("section li > button").first();
  if (await row.count()) { await tap(row); await g.waitForSelector("[data-testid=replay-say]"); const p0 = await g.innerText("[data-testid=replay-say]"); await g.waitForTimeout(2500); ok["replay moves"] = p0 !== (await g.innerText("[data-testid=replay-say]")); await tap(btn("Pause")); await g.locator("input[type=range]").evaluate((e) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(e, e.max); e.dispatchEvent(new Event("input", { bubbles: true })); }); await g.waitForTimeout(800); ok["replay end"] = await g.innerText("[data-testid=replay-say]"); await shot("replay"); await tap(btn("Close replay")); } else ok.replay = "no recorded setup to replay";
  await tap(btn("Evidence")); await g.waitForTimeout(1500); await tap(g.locator("button[aria-expanded]").first()); await g.waitForTimeout(300); await shot("evidence", true); await wide("evidence");
  await tap(btn("50x what-if")); await g.waitForSelector("[data-testid=stress]"); await shot("whatif", true); await wide("what-if"); ok["50x"] = (await g.innerText("[data-testid=stress]")).replace(/\n/g, " | ");
  await tap(btn("Now")); await g.waitForTimeout(500); await g.route("**/api/signals", (x) => x.abort()); await g.waitForTimeout(2500); ok["says when it stops updating"] = await g.locator("text=stopped updating").count() === 1;
  for (const [k, v] of Object.entries(ok)) console.log(k, ":", v); console.log("page errors:", errs.filter((e) => !/ERR_FAILED/.test(e))); await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
