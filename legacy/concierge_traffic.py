"""Backfill gen_ai traces for the Krimple Securities mobile "Concierge" agent.

One trace = one chat message from the mobile app:

  krimple-mobile        concierge send_message            (CLIENT, root)
  concierge-api         POST /v1/concierge/messages        (SERVER)
  concierge-agent       invoke_agent Concierge             (gen_ai invoke_agent)
  concierge-agent         chat claude-sonnet-5-5           (gen_ai chat, one per model turn)
  concierge-agent           POST                           (HTTP attempt to the provider, retries)
  concierge-agent         execute_tool <tool>              (gen_ai execute_tool)
  portfolio/transfers/trading-service  <route>             (SERVER, the tool's backend)

Business fields (customer, account, intent, entry point, campaign) ride on
every span, as Baggage would carry them.

Spikes: a "Q4 rebalance reminder" push goes to premium customers. Their
rebalance chats use many reasoning tokens. The org hits the provider's output
token rate limit on claude-sonnet-5-5, so chat calls get HTTP 429. The SDK
retries twice, then gives up, and the app shows "Something went wrong...".
Every user on that model is hit, not only the campaign users.

Usage:
  python3 -m legacy.concierge_traffic --start 2026-10-14T00:00Z --hours 8 \
      --spike 2026-10-14T02:30Z --spike 2026-10-14T05:15Z [--dry-run]
"""
import argparse, json, math, random, time, uuid
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.trace import SpanKind, set_span_in_context, Status, StatusCode
from common import env, runlog
from common import timeutil as cm  # parse_utc, fmt_utc, MIN

env.load_env()

VERSION = "2026.10.3"  # keep constant across runs
SPIKE_MIN = 15
PROVIDER, MAIN_MODEL, FAST_MODEL = "anthropic", "claude-sonnet-5-5", "claude-haiku-5-5"
PRICE = {MAIN_MODEL: (3.0, 15.0, 0.30), FAST_MODEL: (1.0, 5.0, 0.10)}  # $/MTok in, out, cache read
AGENT = {"gen_ai.agent.name": "Concierge", "gen_ai.agent.id": "agt_concierge_prod",
         "gen_ai.agent.version": "4.2.0", "gen_ai.provider.name": PROVIDER}
APP_TIMEOUT_MS = 30000
SYSTEM_TOKENS = 3400  # system prompt + tool definitions, mostly cached

ap = argparse.ArgumentParser()
ap.add_argument("--start", required=True, help="UTC start, e.g. 2026-10-14T00:00Z")
ap.add_argument("--hours", type=float, default=8)
ap.add_argument("--spike", action="append", default=[], help="UTC spike start (push campaign)")
ap.add_argument("--rate", type=float, default=0.3, help="average chat messages per second")
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()

START = cm.parse_utc(a.start)
END = START + int(a.hours * 60 * cm.MIN)
SPIKES = sorted(cm.parse_utc(s) for s in a.spike)
if END > time.time_ns():
    raise SystemExit(f"End {cm.fmt_utc(END)} is in the future.")
for s in SPIKES:
    if not (START + 30 * cm.MIN <= s <= END - (SPIKE_MIN + 30) * cm.MIN):
        raise SystemExit(f"Spike {cm.fmt_utc(s)} must be 30+ min inside the window.")
print(f"window {cm.fmt_utc(START)} -> {cm.fmt_utc(END)}; spikes: "
      + (", ".join(cm.fmt_utc(s) for s in SPIKES) or "none"))
if a.dry_run:
    raise SystemExit(0)

RUN_ID = runlog.new_run_id()
providers = {}
def tracer(svc):
    if svc not in providers:
        p = TracerProvider(resource=Resource.create({"service.name": svc, "service.version": VERSION,
                                                     "deployment.environment.name": "production",
                                                     "run.id": RUN_ID}))
        p.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=env.otlp_url("traces"), headers={"x-honeycomb-team": env.require_key("HONEYCOMB_API_KEY")}),
                                                max_queue_size=500_000, max_export_batch_size=512,
                                                schedule_delay_millis=200))
        providers[svc] = p
    return providers[svc].get_tracer(svc)

rng = random.Random(8086)  # catalog seed
def ln(median, sigma): return median * math.exp(rng.gauss(0, sigma))
def pick(options, w=1):
    r, acc = rng.random(), 0
    for o in options:
        acc += o[w]
        if r < acc: return o
    return options[-1]

STATES = [("TX", "southwest"), ("CA", "west"), ("NY", "northeast"), ("FL", "southeast"), ("IL", "midwest"),
          ("WA", "west"), ("PA", "northeast"), ("GA", "southeast"), ("CO", "mountain"), ("AZ", "southwest")]
DEVICES = {"android": [("Pixel 9", "16"), ("Galaxy S25", "16"), ("Pixel 8a", "15"), ("Galaxy A55", "15")],
           "ios": [("iPhone 17", "26.0"), ("iPhone 16", "26.0"), ("iPhone 15", "18.6")]}

def customer():
    tier = pick([("standard", .70), ("premium", .24), ("private_client", .06)])[0]
    st = rng.choice(STATES)
    plat = pick([("android", .55), ("ios", .45)])[0]
    dev = rng.choice(DEVICES[plat])
    pv = ln({"standard": 18000, "premium": 160000, "private_client": 1400000}[tier], .7)
    return {"customer.id": f"cus_{rng.getrandbits(32):08x}", "customer.tier": tier,
            "customer.tenure_days": int(min(3000, max(5, ln(500, 1.0)))),
            "customer.state": st[0], "customer.region": st[1],
            "account.id": f"acct_{rng.getrandbits(32):08x}",
            "account.type": pick([("individual", .55), ("joint", .15), ("ira", .18), ("roth_ira", .12)])[0],
            "portfolio.value_usd": round(pv, 2),
            "portfolio.value_bucket": "<$25k" if pv < 25e3 else "$25k-250k" if pv < 250e3 else
                                      "$250k-1M" if pv < 1e6 else ">$1M",
            "account.cash_balance_usd": round(pv * rng.uniform(.03, .15), 2),
            "os.type": "linux" if plat == "android" else "darwin",
            "os.name": "Android" if plat == "android" else "iOS", "os.version": dev[1],
            "device.model.name": dev[0], "app.platform": plat,
            "app.build": pick([("4.18.2", .70), ("4.18.1", .22), ("4.17.9", .08)])[0]}

CUSTOMERS = [customer() for _ in range(3000)]
PREMIUM = [c for c in CUSTOMERS if c["customer.tier"] in ("premium", "private_client")]

# intent, weight, ui input, chip/sample text, tools, ui card
INTENTS = [
    ("show_portfolio", .30, "Show my portfolio", ["get_portfolio_allocation"], "portfolio_chart"),
    ("show_pending_trades", .18, "Show my pending trades", ["list_pending_trades"], "pending_trades"),
    ("open_transfer", .16, "Transfer money", ["get_cash_balance", "open_transfer_form"], "transfer_form"),
    ("add_cash", .10, "Add $400.00 to my account.", ["create_cash_transfer"], "transfer_confirmation"),
    ("rebalance_portfolio", .08, "Rebalance my portfolio", ["get_portfolio_allocation", "propose_rebalance"],
     "rebalance_plan"),
    ("general_question", .18, "What is my dividend income this year?", [], "text"),
]
TOOLS = {  # tool -> (service, route, median ms, description)
    "get_portfolio_allocation": ("portfolio-service", "GET /v1/portfolios/{id}/allocation", 45,
                                 "Return asset-class allocation for the account"),
    "list_pending_trades": ("trading-service", "GET /v1/orders?status=pending", 60, "List open orders"),
    "get_cash_balance": ("transfers-service", "GET /v1/accounts/{id}/cash", 30, "Return settled cash balance"),
    "open_transfer_form": ("concierge-agent", None, 3, "Render the transfer form card in the app"),
    "create_cash_transfer": ("transfers-service", "POST /v1/transfers", 180,
                             "Create a pending ACH deposit or withdrawal for user review"),
    "propose_rebalance": ("portfolio-service", "POST /v1/portfolios/{id}/rebalance-proposals", 420,
                          "Build a tax-aware rebalance proposal"),
}
CHIPS = {i[2] for i in INTENTS if i[0] != "add_cash" and i[0] != "general_question"}


def spike_at(t):
    for s in SPIKES:
        e = s + SPIKE_MIN * cm.MIN
        if s <= t < e:
            return math.sin(math.pi * (t - s) / (e - s))
    return 0.0


def cost(model, inp, out, cached):
    pi, po, pc = PRICE[model]
    return ((inp - cached) * pi + cached * pc + out * po) / 1e6


def emit(t0, cust, intent, entry, campaign, f):
    ms = lambda m: t0 + int(m * 1_000_000)
    name, _, text, tools, card = intent
    conv = f"conv_{rng.getrandbits(40):010x}"
    biz = {**cust, "concierge.intent": name, "app.entry_point": entry,
           "ui.input_mode": "quick_reply" if text in CHIPS else "free_text",
           "gen_ai.conversation.id": conv, **({"campaign.id": campaign} if campaign else {})}
    def sp(svc, nm, start, parent=None, kind=SpanKind.INTERNAL, attrs=None):
        ctx = set_span_in_context(parent) if parent is not None else None
        return tracer(svc).start_span(nm, context=ctx, kind=kind, start_time=ms(start),
                                      attributes={**biz, **(attrs or {})})

    root = sp("krimple-mobile", "concierge send_message", 0, kind=SpanKind.CLIENT,
              attrs={"ui.quick_reply": text if text in CHIPS else "none"})
    c = ln(60, .4)  # mobile network
    api = sp("concierge-api", "POST /v1/concierge/messages", c, root, SpanKind.SERVER,
             {"http.request.method": "POST", "http.route": "/v1/concierge/messages"})
    c += ln(8, .3)
    agent = sp("concierge-agent", "invoke_agent Concierge", c, api, attrs={
        **AGENT, "gen_ai.operation.name": "invoke_agent", "gen_ai.request.model": MAIN_MODEL})
    tot_in = tot_out = 0; tot_cost = 0.0; failed = None; turns = 0; tools_run = 0
    rebalance = name == "rebalance_portfolio"

    def chat(c, turn, tool_calls):
        """One model turn with SDK retries. Returns (end, error.type or None)."""
        nonlocal tot_in, tot_out, tot_cost, turns
        turns += 1
        inp = SYSTEM_TOKENS + int(ln(220, .4)) + turn * int(ln(600 if rebalance else 250, .4))
        cached = SYSTEM_TOKENS if rng.random() < .93 else 0
        reasoning = int(ln(1200, .4)) if rebalance and turn == 1 else int(ln(120, .5))
        out = int(ln(90, .3)) if tool_calls else int(ln(520 if rebalance else 180, .4))
        ch = sp("concierge-agent", f"chat {MAIN_MODEL}", c, agent, SpanKind.CLIENT, {
            "gen_ai.operation.name": "chat", "gen_ai.provider.name": PROVIDER,
            "gen_ai.request.model": MAIN_MODEL, "gen_ai.request.max_tokens": 8192 if rebalance else 2048,
            "gen_ai.request.temperature": 0.2, "gen_ai.request.stream": True,
            "gen_ai.output.type": "text", "gen_ai.prompt.name": "concierge-system-v31",
            "server.address": "api.anthropic.com", "server.port": 443, "concierge.turn": turn,
            **({"gen_ai.input.messages": json.dumps([{"role": "user", "parts": [
                {"type": "text", "content": text}]}])} if turn == 1 else {})})
        attempt, err = 0, None
        while True:
            h = sp("concierge-agent", "POST", c, ch, SpanKind.CLIENT, {
                "http.request.method": "POST", "url.full": "https://api.anthropic.com/v1/messages",
                "server.address": "api.anthropic.com", "http.request.resend_count": attempt})
            limited = f > 0 and rng.random() < 0.15 + 0.80 * f
            if limited:
                c += ln(180, .4)
                ra = rng.choice([4, 6, 8, 11, 14])
                h.set_attributes({"http.response.status_code": 429, "error.type": "rate_limit_error",
                                  "anthropic.ratelimit.output_tokens.limit": 400000,
                                  "anthropic.ratelimit.output_tokens.remaining": 0,
                                  "http.response.header.retry-after": ra})
                h.set_status(Status(StatusCode.ERROR, "429 rate_limit_error"))
                h.end(ms(c))
                if attempt == 2:
                    err = "rate_limit_error"; break
                attempt += 1
                c += ra * 1000  # SDK honours retry-after
                continue
            ttfc = ln(900 if rebalance and turn == 1 else 550, .35)
            gen = ttfc + out * ln(14, .2) + (reasoning * ln(5, .2) if rebalance and turn == 1 else 0)
            c += gen
            h.set_attributes({"http.response.status_code": 200})
            h.end(ms(c))
            break
        if err:
            ch.set_attributes({"error.type": err, "http.response.status_code": 429,
                               "gen_ai.provider.retry_count": attempt})
            ch.set_status(Status(StatusCode.ERROR, "Provider rate limit: output tokens per minute"))
            ch.end(ms(c)); return c, err
        usd = cost(MAIN_MODEL, inp, out + reasoning, cached)
        tot_in += inp; tot_out += out + reasoning; tot_cost += usd
        ch.set_attributes({"gen_ai.response.model": MAIN_MODEL, "gen_ai.response.id": f"msg_{uuid.uuid4().hex[:24]}",
                           "gen_ai.response.finish_reasons": ["tool_use" if tool_calls else "end_turn"],
                           "gen_ai.response.time_to_first_chunk": round(ttfc / 1000, 3),
                           "gen_ai.usage.input_tokens": inp, "gen_ai.usage.output_tokens": out + reasoning,
                           "gen_ai.usage.cache_read.input_tokens": cached,
                           "gen_ai.usage.reasoning.output_tokens": reasoning,
                           "gen_ai.provider.retry_count": attempt, "concierge.cost_usd": round(usd, 6)})
        ch.end(ms(c)); return c, None

    # Model turn 1 picks tools; tool calls; model turn 2 writes the answer
    c, failed = chat(c + 2, 1, bool(tools))
    if not failed and tools:
        for tool in tools:
            svc, route, med, desc = TOOLS[tool]
            ts = sp("concierge-agent", f"execute_tool {tool}", c, agent, attrs={
                "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool,
                "gen_ai.tool.type": "function", "gen_ai.tool.description": desc,
                "gen_ai.tool.call.id": f"toolu_{uuid.uuid4().hex[:20]}"})
            d = ln(med, .4)
            if route:
                b = sp(svc, route, c + 2, ts, SpanKind.SERVER, {"http.route": route.split(" ", 1)[1],
                                                                 "http.request.method": route.split(" ", 1)[0],
                                                                 "http.response.status_code": 200})
                b.end(ms(c + 2 + d))
            if tool == "create_cash_transfer":
                ts.set_attributes({"transfer.direction": "deposit", "transfer.amount_usd": 400.0,
                                   "transfer.rail": "ach"})
            c += d + 4; ts.end(ms(c)); tools_run += 1
        c, failed = chat(c + 2, 2, False)

    agent.set_attributes({"gen_ai.usage.input_tokens": tot_in, "gen_ai.usage.output_tokens": tot_out,
                          "concierge.cost_usd": round(tot_cost, 6), "concierge.model_turns": turns,
                          "concierge.tool_calls": tools_run})
    if failed:
        agent.set_attributes({"error.type": failed})
        agent.set_status(Status(StatusCode.ERROR, "Agent run failed: provider rate limit"))
    c += ln(4, .3); agent.end(ms(c))
    api.set_attributes({"http.response.status_code": 503 if failed else 200,
                        **({"error.type": failed} if failed else {})})
    if failed: api.set_status(Status(StatusCode.ERROR, "503 upstream model unavailable"))
    c += ln(3, .3); api.end(ms(c))
    c += ln(60, .4) + ln(40, .4)  # network back + render
    if c > APP_TIMEOUT_MS:  # the app stops waiting, whatever the backend does
        failed, c = "client_timeout", APP_TIMEOUT_MS
    fb = "none" if failed else pick([("thumbs_up", .18), ("thumbs_down", .04 + (.06 if c > 9000 else 0)),
                                    ("none", .78)])[0]
    root.set_attributes({"app.timeout_ms": APP_TIMEOUT_MS, "ui.card": "error_bubble" if failed else card,
                         "ui.response_shown": "Something went wrong…" if failed else "answer",
                         "ui.feedback": fb, "concierge.wait_ms": round(c, 1),
                         "concierge.cost_usd": round(tot_cost, 6),
                         "gen_ai.usage.input_tokens": tot_in, "gen_ai.usage.output_tokens": tot_out,
                         **({"error.type": failed} if failed else {})})
    if failed: root.set_status(Status(StatusCode.ERROR, "Something went wrong"))
    root.end(ms(c))
    return failed is not None, c


rng.seed(random.SystemRandom().getrandbits(64))  # traffic randomness differs per run
CAMPAIGN = "q4-rebalance-nudge"
REBAL = INTENTS[4]
t, n, fails, worst = START, 0, 0, 0
while t < END:
    f = spike_at(t)
    if f > 0 and rng.random() < 0.65 * f:  # campaign surge: premium users tap the push
        fail, w = emit(t, rng.choice(PREMIUM), REBAL, "push_notification", CAMPAIGN, f)
    else:
        fail, w = emit(t, rng.choice(CUSTOMERS), pick(INTENTS),
                       pick([("chat_tab", .80), ("home_banner", .15), ("push_notification", .05)])[0], None, f)
    n += 1; fails += fail; worst = max(worst, w)
    hour = (t / 1e9 / 3600) % 24  # US market hours peak around 15Z-20Z
    rate = a.rate * (1 + 0.5 * math.sin(2 * math.pi * (hour - 11.5) / 24)) * (1 + 3 * f)
    t += int(rng.expovariate(rate) * 1e9)

for p in providers.values(): p.shutdown()
summary = (f"run_id={RUN_ID} messages={n} failed={fails} worst_wait_ms={worst:.0f} "
           f"window={cm.fmt_utc(START)}..{cm.fmt_utc(END)} spikes={','.join(cm.fmt_utc(s) for s in SPIKES)}")
print(summary)
runlog.log_run("concierge", summary)
