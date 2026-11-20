// The browser load generator: headless Chromium, Firefox and WebKit (desktop and phone sizes) that use the web app like account
// holders do. Each visit signs in on /signin, may look at a page or two, opens the Concierge, clicks a starter chip or types a
// question, answers the cards (Confirm, the transfer form, chips, "Where is it?"), sometimes rates an answer, and leaves. Everything
// goes through the web frontend, so the browser's own OpenTelemetry instrumentation sends its spans and logs to /otlp like a person's.
//
// It obeys the same switch as the Python load generator: every 5 s it reads GET /api/ops/loadgen as SYS-loadgen and runs only while
// `enabled` is true. Every 15 s it adds its conversations, turns and errors to POST /api/ops/loadgen/stats. It never exits.
//
//   node loadgen.mjs              run for ever
//   node loadgen.mjs --once       one visit per browser engine, whatever the switch says; exits 1 when a visit fails
//   node loadgen.mjs --dry-run    print ten planned visits (engine, device, customer, flow) and open no browser
import net from "node:net";
import { chromium, devices, firefox, webkit } from "playwright";

const env = process.env;
const WEB_URL = (env.WEB_URL || "http://web:8080").replace(/\/$/, "");
let browserUrl = WEB_URL;   // where the browsers go: WEB_URL, or a local forward to it (see secureOrigin)
const SESSIONS = Math.max(1, Number(env.BROWSER_SESSIONS) || 2);   // visits at the same time; each one is its own browser
const MOBILE_SHARE = env.BROWSER_MOBILE_SHARE ? Number(env.BROWSER_MOBILE_SHARE) : 0.4;
const GAP_S = (env.BROWSER_GAP_S || "5-20").split("-").map(Number);   // seconds between one visit and the next in the same slot
const OPS_USER = "SYS-loadgen";
// ANSWER_MS: how long a person waits for an answer. After asking to value every holding, WAIT_VALUATION of them wait for the whole job
// (VALUATION_ANSWER_MS, past concierge-api's 300 s cap); the others give up as on any turn, and the specialist's run goes on without them.
// VALUATION_GAP_MS: at most one valuation visit per this long; a whale's runaway takes about 3 min and goes on after the person gives up.
const POLL_MS = 5_000, STATS_MS = 15_000, ANSWER_MS = 90_000, VALUATION_ANSWER_MS = 320_000, WAIT_VALUATION = 0.3, VALUATION_GAP_MS = 240_000;
let valuationAt = -Infinity;   // when the last valuation visit was planned

const ENGINES = { chromium, firefox, webkit };
// Playwright's Firefox cannot emulate a phone (no isMobile), so Firefox visits are desktop only.
const DEVICES = {
  chromium: { desktop: ["Desktop Chrome", "Desktop Chrome HiDPI", "Desktop Edge"], mobile: ["Pixel 8", "Pixel 7", "Galaxy S24"] },
  firefox: { desktop: ["Desktop Firefox", "Desktop Firefox HiDPI"], mobile: [] },
  webkit: { desktop: ["Desktop Safari"], mobile: ["iPhone 16", "iPhone 15 Pro", "iPad Pro 11"] },
};
const MIX = parseMix(env.BROWSER_MIX || "chromium:2,firefox:1,webkit:1");
const PLACES = [["en-US", "America/New_York"], ["en-US", "America/Chicago"], ["en-US", "America/Los_Angeles"], ["en-GB", "Europe/London"], ["en-CA", "America/Toronto"]];

// The first message of a visit, with the weights of the Python load generator (loadgen/conversation.py START_FLOWS). `chip` is the
// starter button on an empty chat; `asks` are typed instead (all phrases the scripted Concierge understands, SPEC 3.3).
const FLOWS = {
  portfolio: { weight: 0.28, chip: "Show my portfolio", asks: ["How is my money split up right now?", "What do I own?", "Can you show my holdings by asset class?"] },
  trades: { weight: 0.18, chip: "Show my pending trades", asks: ["any trades waiting?", "What trades are pending?", "Which orders haven't gone through yet?"] },
  transfer: { weight: 0.22, chip: "Transfer money", asks: ["I want to move some money", "transfer funds"] },
  rebalance: { weight: 0.1, chip: "Rebalance my portfolio", asks: ["I'd like to rebalance", "help me rebalance my portfolio"] },
  general: { weight: 0.22, chip: null, asks: ["How do index funds work?", "What's the difference between a Roth and a traditional IRA?", "Is now a good time to buy bonds?",
    "How much cash should I keep on hand?", "Can you explain what a limit order is?", "What are your trading hours?", "How are dividends taxed?"] },
  valuation: { weight: 0.03, chip: "Value every holding", asks: ["Give me a valuation of every holding I have", "Can you price everything I own, asset by asset?"] },
};
const PAGES = ["Dashboard", "Trades", "Transfers", "Tickets"];

const counters = { conversations: 0, turns: 0, errors: 0 };
let settings = { enabled: false };
let customers = [];          // [{id, whale}]
const busy = new Set();      // customers in a visit now
const open = new Set();      // browsers open now, closed on SIGTERM

// --- small helpers ---

function parseMix(s) {
  const mix = Object.fromEntries(s.split(",").map((p) => p.trim().split(":")).filter(([e]) => e in DEVICES).map(([e, w]) => [e, Number(w ?? 1) || 0]));
  if (!Object.values(mix).some((w) => w > 0)) throw new Error(`BROWSER_MIX names no engine: ${s}`);
  return mix;
}
const log = (msg) => console.log(`${new Date().toISOString()} ${msg}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const uniform = (a, b) => a + Math.random() * (b - a);
const pick = (xs) => xs[Math.floor(Math.random() * xs.length)];
const weighted = (obj, w = (v) => v) => {
  const entries = Object.entries(obj), total = entries.reduce((s, [, v]) => s + w(v), 0);
  let r = Math.random() * total;
  for (const [k, v] of entries) if ((r -= w(v)) < 0) return k;
  return entries[entries.length - 1][0];
};
/** True when the locator finds an enabled element now (isEnabled alone would wait for one to appear). */
const present = async (loc) => (await loc.count()) > 0 && loc.first().isEnabled();
/** Seconds a person waits before the next thing, roughly log-normal around `median`. */
const think = (median, max = 25) => sleep(Math.min(max, median * Math.exp(0.5 * (Math.random() + Math.random() + Math.random() - 1.5))) * 1000);

/** The app needs a secure context (it calls crypto.randomUUID, which browsers only have on https, localhost and 127.0.0.1). People
 * reach it over https; inside the cluster it is plain http://web:8080. So the browsers get http://127.0.0.1:<port>, which this
 * process forwards to WEB_URL byte for byte. */
async function secureOrigin() {
  const u = new URL(WEB_URL);
  if (u.protocol !== "http:" || ["localhost", "127.0.0.1", "[::1]"].includes(u.hostname)) return WEB_URL;
  const server = net.createServer((client) => {
    const upstream = net.connect(Number(u.port) || 80, u.hostname);
    client.on("error", () => upstream.destroy());
    upstream.on("error", () => client.destroy());
    client.pipe(upstream).pipe(client);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return `http://127.0.0.1:${server.address().port}`;
}

// --- the API, from this process (not a browser): the switch, the customers and the stats ---

let opsToken = null;
async function opsCall(method, path, body) {
  for (const attempt of [1, 2]) {
    if (!opsToken) {
      const r = await fetch(`${WEB_URL}/api/login`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ user_id: OPS_USER }), signal: AbortSignal.timeout(10_000) });
      if (!r.ok) throw new Error(`sign-in as ${OPS_USER}: ${r.status}`);
      opsToken = (await r.json()).token;
    }
    const r = await fetch(`${WEB_URL}${path}`, {
      method, signal: AbortSignal.timeout(10_000),
      headers: { authorization: `Bearer ${opsToken}`, ...(body ? { "content-type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (r.status === 401 && attempt === 1) { opsToken = null; continue; }
    if (!r.ok) throw new Error(`${method} ${path}: ${r.status}`);
    return r.json();
  }
}

async function loadCustomers() {
  const r = await fetch(`${WEB_URL}/api/personas`, { signal: AbortSignal.timeout(10_000) });
  if (!r.ok) throw new Error(`GET /api/personas: ${r.status}`);
  customers = (await r.json()).customers.map((p) => ({ id: p.id, whale: String(p.note ?? "").startsWith("Whale") }));
}

async function pollLoop() {
  for (;;) {
    try {
      if (!customers.length) await loadCustomers();
      const s = await opsCall("GET", "/api/ops/loadgen");
      if (Boolean(s.enabled) !== Boolean(settings.enabled)) log(`load generator switched ${s.enabled ? "on" : "off"}`);
      settings = s;
    } catch (e) {
      log(`could not read the settings (${e.message}); keeping the last ones`);
    }
    await sleep(POLL_MS);
  }
}

async function statsLoop() {
  for (;;) {
    await sleep(STATS_MS);
    const delta = { ...counters };
    if (!Object.values(delta).some(Boolean)) continue;
    try {
      await opsCall("POST", "/api/ops/loadgen/stats", delta);
      for (const k in delta) counters[k] -= delta[k];
    } catch (e) {
      log(`could not report the counts (${e.message}); they go with the next report`);
    }
  }
}

// --- one visit ---

function plan(engine = weighted(MIX)) {
  const kinds = DEVICES[engine].mobile.length && Math.random() < MOBILE_SHARE ? "mobile" : "desktop";
  const device = pick(DEVICES[engine][kinds]);
  const free = customers.filter((c) => !busy.has(c.id));
  let flow = weighted(FLOWS, (f) => f.weight);
  // the whales are the ones whose valuation overflows the context window; most valuation asks come from them
  const whales = free.filter((c) => c.whale);
  const customer = flow === "valuation" && whales.length && Math.random() < 0.6 ? pick(whales) : pick(free.length ? free : customers);
  if (customer?.whale && flow !== "valuation" && Math.random() < 0.25) flow = "valuation";
  if (flow === "valuation") {
    if (Date.now() - valuationAt < VALUATION_GAP_MS) flow = weighted(Object.fromEntries(Object.entries(FLOWS).filter(([k]) => k !== "valuation")), (f) => f.weight);
    else valuationAt = Date.now();
  }
  return { engine, device, customer: customer?.id, flow, place: pick(PLACES) };
}

class Visit {
  constructor(p) {
    Object.assign(this, p);
    this.touch = Boolean(devices[p.device].hasTouch);
    this.turns = 0;
    this.result = "done";
    this.telemetry = { sent: 0, failed: 0, pending: 0 };
  }

  get label() {
    return `${this.customer} on ${this.engine} (${this.device})`;
  }

  /** A tap on a touch screen, a click with a mouse. */
  press(locator) {
    return this.touch ? locator.tap() : locator.click();
  }

  async run() {
    const browser = await ENGINES[this.engine].launch({ headless: true, args: this.engine === "chromium" ? ["--disable-dev-shm-usage"] : [] });
    open.add(browser);
    const t0 = Date.now();
    try {
      const { defaultBrowserType, ...device } = devices[this.device];
      void defaultBrowserType;
      const context = await browser.newContext({ ...device, baseURL: browserUrl, locale: this.place[0], timezoneId: this.place[1] });
      context.setDefaultTimeout(30_000);
      // the browser's own telemetry exports; counted so that the visit waits for them before it closes the browser
      const isOtlp = (req) => new URL(req.url()).pathname.startsWith("/otlp/");
      context.on("request", (req) => { if (isOtlp(req)) this.telemetry.pending++; });
      context.on("requestfinished", async (req) => {
        if (!isOtlp(req)) return;
        this.telemetry.pending--;
        const res = await req.response().catch(() => null);
        this.telemetry[res && res.ok() ? "sent" : "failed"]++;
      });
      context.on("requestfailed", (req) => { if (isOtlp(req)) { this.telemetry.pending--; this.telemetry.failed++; } });
      this.page = await context.newPage();
      await this.signIn();
      if (Math.random() < 0.35) await this.browse(pick(PAGES.slice(1)));
      await this.chat();
      if (Math.random() < 0.2) await this.browse(pick(PAGES));
      await this.leave();
    } finally {
      open.delete(browser);
      await browser.close().catch(() => {});
    }
    const t = this.telemetry;
    log(`${this.label}: ${this.flow}, ${this.turns} turns, ${this.result}, ${Math.round((Date.now() - t0) / 1000)} s, telemetry posts ${t.sent} ok ${t.failed} failed`);
    return this.result;
  }

  async signIn() {
    const page = this.page;
    await page.goto("/signin");
    const search = page.getByLabel("Search by name, ID or email");
    await this.press(search);
    await search.pressSequentially(this.customer, { delay: uniform(50, 150) });
    await this.press(page.locator(`button.persona[title$="(${this.customer})"]`));
    await page.waitForURL((url) => url.pathname === "/");
    await page.locator(".page").first().waitFor();
    await think(3);
  }

  async browse(name) {
    await this.press(this.page.getByRole("navigation", { name: "Main" }).getByRole("link", { name, exact: true }));
    await think(4);
  }

  async chat() {
    const page = this.page;
    await this.press(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Concierge", exact: true }));
    await page.locator(".chat-welcome .chip").first().waitFor();
    await think(2);
    const f = FLOWS[this.flow];
    if (f.chip && Math.random() < 0.7) await this.answer(() => this.press(page.locator(".chat-welcome .chip", { hasText: f.chip })));
    else await this.answer(() => this.type(pick(f.asks)));
    // the follow-ups: whatever the last answer offers
    for (let step = 0; step < 4 && this.result === "done"; step++) {
      await think(4);
      if (!(await this.followUp())) break;
    }
  }

  async type(text) {
    const box = this.page.getByLabel("Message");
    await this.press(box);
    await box.pressSequentially(text, { delay: uniform(30, 110) });
    if (this.touch) await this.press(this.page.getByRole("button", { name: "Send", exact: true }));
    else await this.page.keyboard.press("Enter");
  }

  /** Sends one message (`send` presses or types) and waits for the answer or the error bubble. Tries again once after an error. */
  async answer(send, retried = false) {
    const page = this.page;
    const before = await page.locator(".msg-meta").count();
    await send();
    this.turns++;
    counters.turns++;
    if (this.turns === 1) counters.conversations++;
    const answered = page.locator(".msg-meta").nth(before), failed = page.locator(".bubble-error");
    try {
      await answered.or(failed).first().waitFor({ timeout: this.flow === "valuation" && Math.random() < WAIT_VALUATION ? VALUATION_ANSWER_MS : ANSWER_MS });
    } catch {
      this.result = "abandoned";   // no answer in time: the person gives up and leaves
      return;
    }
    if (await failed.isVisible()) {
      counters.errors++;
      if (!retried && Math.random() < 0.5) {
        await think(3);
        return this.answer(() => this.press(page.getByRole("button", { name: "Try again" })), true);
      }
      this.result = "error";
      return;
    }
    if (Math.random() < 0.15) {
      await think(2);
      await this.press(this.last().getByRole("button", { name: Math.random() < 0.75 ? "Good answer" : "Bad answer" }));
    }
  }

  last() {
    return this.page.locator(".msg.msg-assistant:has(.msg-meta)").last();
  }

  /** One more turn from the cards of the last answer. False when there is nothing more to do. */
  async followUp() {
    const last = this.last();
    const confirm = last.getByRole("button", { name: "Confirm", exact: true });
    if (await present(confirm)) {
      const yes = Math.random() < 0.88;
      await this.answer(() => this.press(yes ? confirm : last.getByRole("button", { name: "Cancel", exact: true })));
      return yes && Math.random() < 0.6;   // after a confirm, often ask where it is
    }
    const amount = last.locator("#card-amount");
    if (await present(amount)) {
      if (Math.random() < 0.3) await this.press(last.getByRole("button", { name: "Withdraw", exact: true }));
      // now and then more than $10,000, which compliance holds
      const dollars = Math.random() < 0.05 ? uniform(10_500, 15_000) : Math.exp(uniform(Math.log(25), Math.log(2_500)));
      await amount.fill(dollars.toFixed(2));
      await think(2);
      await this.answer(() => this.press(last.locator("button[type=submit]")));
      return true;
    }
    const where = last.getByRole("button", { name: "Where is it?" });
    if (await present(where)) {
      await this.answer(() => this.press(where.first()));
      return Math.random() < 0.35;
    }
    const chips = last.locator(".chip:enabled");
    const n = await chips.count();
    if (n && Math.random() < 0.5) {
      await this.answer(() => this.press(chips.nth(Math.floor(Math.random() * n))));
      return true;
    }
    return false;
  }

  /** Reads the last page for a while, so the SDK's batch export runs, then leaves (pagehide) and waits for the exports in flight. */
  async leave() {
    await sleep(uniform(6, 12) * 1000);
    await this.drain();
    await this.page.goto("about:blank").catch(() => {});
    await sleep(500);
    await this.drain();
  }

  async drain() {
    for (let i = 0; i < 50 && this.telemetry.pending > 0; i++) await sleep(100);
  }
}

async function visit(p) {
  busy.add(p.customer);
  try {
    return await new Visit(p).run();
  } catch (e) {
    counters.errors++;
    log(`${p.customer} on ${p.engine} (${p.device}) failed: ${String(e.message).split("\n")[0]}`);
    return "failed";
  } finally {
    busy.delete(p.customer);
  }
}

async function slot(n) {
  await sleep(n * uniform(2, 6) * 1000);   // the slots start a few seconds apart
  for (;;) {
    if (!settings.enabled || !customers.length) {
      await sleep(2_000);
      continue;
    }
    await visit(plan());
    await sleep(uniform(...GAP_S) * 1000);
  }
}

async function main() {
  const args = process.argv.slice(2);
  if (args.includes("--dry-run")) {
    customers = Array.from({ length: 60 }, (_, i) => ({ id: `CUS-${String(i + 1).padStart(4, "0")}`, whale: i >= 57 }));
    for (let i = 0; i < 10; i++) { const p = plan(); log(`${p.customer} on ${p.engine} (${p.device}, ${p.place.join(" ")}): ${p.flow}`); }
    return;
  }
  browserUrl = await secureOrigin();
  if (args.includes("--once")) {
    await loadCustomers();
    const results = await Promise.all(Object.keys(MIX).filter((e) => MIX[e] > 0).map((e) => visit(plan(e))));
    process.exit(results.every((r) => r !== "failed") ? 0 : 1);
  }
  log(`browser load generator started against ${WEB_URL}${browserUrl === WEB_URL ? "" : ` (browsers use ${browserUrl})`}: ${SESSIONS} at a time, mix ${JSON.stringify(MIX)}, ${Math.round(MOBILE_SHARE * 100)}% phones and tablets`);
  pollLoop();
  statsLoop();
  for (let n = 0; n < SESSIONS; n++) slot(n);
}

const stop = async () => {
  await Promise.all([...open].map((b) => b.close().catch(() => {})));
  process.exit(0);
};
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
process.on("unhandledRejection", (e) => log(`unexpected: ${e instanceof Error ? e.stack : e}`));
main();
