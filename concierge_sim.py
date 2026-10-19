"""Simulated Concierge conversations: an Android agent client plus a backend split into services.

Shape comes from the real app in Honeycomb env trading-system-app (see README.md). One user message is
one trace, conversations tie traces together with gen_ai.conversation.id:

  concierge-android          POST                                 CLIENT root (also AppStart, app log events)
  concierge-api                POST /chat                         SERVER  (+ auth.verify_token, session.load, request.validate)
  concierge-orchestrator         invoke_agent Concierge           chat spans, execute_tool ask_<x>_specialist
  <x>-specialist                   invoke_agent <X>Specialist     same start/end as the ask_ tool span; chat + execute_tool
  <x>-service                        <METHOD> <route>             SERVER (tool backend); CLIENT call is in the specialist
                                       SELECT/UPDATE <table>      DB span
  concierge-evals            gen_ai.evaluation.result log records, a few seconds after the invoke_agent they score

Services shared with concierge_traffic.py: concierge-api, portfolio-service, transfers-service.
New here: concierge-android, concierge-orchestrator, four specialists, trades-service (was trading-service).
Everything is built in memory first and checked by validate() (rules R1-R8, see OBJECTIVES.md O3).
Nothing is sent without --env-name and no --dry-run.

Usage:
  python3 concierge_sim.py --start 2026-10-18T14:00Z --hours 6 --dry-run
  python3 concierge_sim.py --self-test
  python3 concierge_sim.py --start ... --hours 6 --env-name <env>        # sends to SIM_HONEYCOMB_API_KEY's env
"""
import argparse, copy, datetime as dt, hashlib, json, math, os, random, sys, time, uuid
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo
from opentelemetry._logs import LogRecord, SeverityNumber
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.id_generator import IdGenerator
from opentelemetry.trace import SpanKind, Status, StatusCode, TraceFlags, set_span_in_context
import card_auth_model as cm  # .env loading, parse_utc / fmt_utc, run ids, runs.log

PROVIDER, MODEL = "anthropic", "claude-haiku-4-5-20251001"
BACKEND_VERSION = "0.1.0-demo"
TOOL_LIMIT_MS, APP_TIMEOUT_MS = 8000, 30000
MS = 1_000_000
CLIENT, SERVER, INTERNAL = SpanKind.CLIENT, SpanKind.SERVER, SpanKind.INTERNAL
R = random.Random(1)  # traffic randomness; reseeded in generate()
SPANS, LOGS = InMemorySpanExporter(), InMemoryLogRecordExporter()


def ms(x): return int(x * MS)
def ln(median, sigma): return median * math.exp(R.gauss(0, sigma))
def tok(s): return max(1, len(s) // 4)
def jd(x): return json.dumps(x, ensure_ascii=False, separators=(",", ":"))
def hexid(n): return f"{R.getrandbits(n * 4):0{n}x}"
def toolu(): return "toolu_" + "".join(R.choice("ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz0123456789") for _ in range(24))
def msg_id(): return "msg_" + "".join(R.choice("ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz0123456789") for _ in range(24))


class Ids(IdGenerator):  # seeded, so a dry run is repeatable
    def generate_span_id(self): return R.getrandbits(64) or 1
    def generate_trace_id(self): return R.getrandbits(128) or 1


# ----------------------------------------------------------------------------- providers
_providers = {}
def _res(attrs): return Resource.create({**attrs, "run.id": RUN_ID})
def provider(svc):
    if svc not in _providers:
        p = TracerProvider(resource=_res({"service.name": svc, "service.version": BACKEND_VERSION,
                                          "deployment.environment.name": "production",
                                          "host.name": hashlib.md5(svc.encode()).hexdigest()[:12],
                                          "host.arch": "arm64"}), id_generator=Ids())
        p.add_span_processor(SimpleSpanProcessor(SPANS))
        _providers[svc] = p
    return _providers[svc]
def tracer(svc, prov=None): return (prov or provider(svc)).get_tracer(svc)
def logger_for(attrs, scope):
    lp = LoggerProvider(resource=_res(attrs))
    lp.add_log_record_processor(SimpleLogRecordProcessor(LOGS))
    return lp.get_logger(scope)


def start(tr, name, kind, parent, s, attrs):
    return tr.start_span(name, context=set_span_in_context(parent) if parent else None, kind=kind,
                         attributes=attrs, start_time=s)


def end(sp, e, err=None, etype=None):
    """Every span ends here with an explicit end time. err is the status message of a failed span."""
    if err:
        sp.set_attribute("error.type", etype)
        sp.set_status(Status(StatusCode.ERROR, err))
        sp.add_event("exception", {"exception.type": etype, "exception.message": err}, timestamp=e)
    sp.end(end_time=e)
    return e


def leaf(tr, name, kind, parent, s, e, attrs, err=None, etype=None):
    return end(start(tr, name, kind, parent, s, attrs), e, err, etype)


def log(lg, ts, body, sev, attrs, parent=None):
    ctx = parent.get_span_context() if parent else None
    lg.emit(LogRecord(timestamp=ts, observed_timestamp=ts, trace_id=ctx.trace_id if ctx else 0,
                      span_id=ctx.span_id if ctx else 0, trace_flags=TraceFlags(TraceFlags.SAMPLED),
                      severity_number=sev, severity_text=sev.name, body=body, attributes=attrs,
                      event_name=attrs.get("event.name")))


# ----------------------------------------------------------------------------- catalog
FIRST = ["Dana", "Marcus", "Priya", "Jordan", "Elena", "Tomás", "Aisha", "Wei", "Chloe", "Omar", "Ingrid", "Sam",
         "Noor", "Luca", "Hannah", "Diego", "Mei", "Rafael", "Grace", "Yusuf", "Freya", "Andre", "Keiko", "Nadia"]
LAST = ["Ruiz", "Okafor", "Shah", "Lindqvist", "Moreau", "Park", "Hassan", "Brennan", "Castillo", "Novak", "Adeyemi",
        "Tanaka", "Kowalski", "Reyes", "Bergström", "Mitchell", "Varga", "Sinclair", "Haddad", "Whitaker"]
SYMBOLS = ["FXA-EQ", "NVD-EQ", "ACM-EQ", "BNDX", "TLT-BD", "VNQ-RE", "GLD-CM", "ORB-EQ", "SPY-IX", "AGG-BD"]
# manufacturer, model name, identifier, os version, api level, build id, emulator
DEVICES = [("Google", "sdk_gphone64_arm64", "sdk_gphone64_arm64", "16", "36", "BE4B.251210.005", True),
           ("Google", "sdk_gphone16k_arm64", "sdk_gphone16k_arm64", "17", "37", "CP41.260831.007", True),
           ("Google", "Pixel 9", "tokay", "16", "36", "BP4A.251205.006", False),
           ("Google", "Pixel 8a", "akita", "16", "36", "BP4A.251205.006", False),
           ("samsung", "Galaxy S25", "SM-S931U", "16", "36", "BP2A.250605.031.A3", False),
           ("Google", "Pixel 10", "frankel", "17", "37", "CP41.260831.007", False)]
CARRIERS = [("T-Mobile", "310", "260"), ("Verizon", "311", "480"), ("AT&T", "310", "410")]
# version, release day (UTC); a customer adopts a release a few days later
RELEASES = [("0.1.0-demo", "2000-01-01"), ("0.1.1-demo", "2026-10-08"), ("0.2.0-demo", "2026-10-14")]

AGENTS = {"portfolio": ("PortfolioSpecialist", "portfolio-specialist", "ask_portfolio_specialist"),
          "trades": ("TradesSpecialist", "trades-specialist", "ask_trades_specialist"),
          "transfers": ("TransfersSpecialist", "transfers-specialist", "ask_transfers_specialist"),
          "rebalance": ("RebalanceSpecialist", "rebalance-specialist", "ask_rebalance_specialist")}
# tool -> backend service, method, route, db operation, table, statement, median ms
TOOLS = {
    "get_portfolio_breakdown": ("portfolio-service", "GET", "/v1/portfolio/breakdown", "SELECT", "holdings",
                                "SELECT asset_class, SUM(quantity * price)::float8 AS value FROM holdings GROUP BY asset_class ORDER BY value DESC", 40),
    "propose_rebalance": ("portfolio-service", "POST", "/v1/rebalance/proposals", "SELECT", "holdings",
                          "SELECT asset_class, symbol, quantity, price FROM holdings", 300),
    "apply_rebalance": ("portfolio-service", "POST", "/v1/rebalance/proposals/{id}/apply", "UPDATE", "holdings",
                        "UPDATE holdings SET quantity = $1 WHERE symbol = $2", 150),
    "list_pending_trades": ("trades-service", "GET", "/v1/trades", "SELECT", "pending_trades",
                            "SELECT id, side, symbol, quantity FROM pending_trades WHERE status = 'pending' ORDER BY id", 25),
    "propose_trade_change": ("trades-service", "POST", "/v1/trades/{id}/changes", "SELECT", "pending_trades",
                             "SELECT id, side, symbol, quantity FROM pending_trades WHERE id = $1", 6),
    "apply_trade_change": ("trades-service", "POST", "/v1/trades/{id}/changes/apply", "UPDATE", "pending_trades",
                           "UPDATE pending_trades SET quantity = $1 WHERE id = $2", 14),
    "propose_transfer": ("transfers-service", "POST", "/v1/transfers/proposals", "SELECT", "account",
                         "SELECT balance FROM account WHERE id = $1", 8),
    "apply_transfer": ("transfers-service", "POST", "/v1/transfers", "UPDATE", "account",
                       "UPDATE account SET balance = balance + $1 WHERE id = $2", 60),
}
SYSTEM = {"Concierge": "You are the Concierge for Fakeco Securities, a pretend broker used for a demo. Be warm, brief, and clear. "
                       "All data is fake. For portfolio questions, ask the portfolio specialist. For pending trades, ask the trades "
                       "specialist. For adding or withdrawing cash, ask the transfers specialist. To rebalance the portfolio, hand off "
                       "to the rebalance specialist, and send it every chip answer and the confirmation too."}


def make_customers(n):
    out, used = [], set()
    while len(out) < n:
        name = f"{R.choice(FIRST)} {R.choice(LAST)}"
        if name in used:
            continue
        used.add(name)
        stocks = R.randint(25, 75); cash = R.randint(3, 12)
        bonds = R.randint(5, max(5, min(35, 100 - stocks - cash - 3)))
        d = DEVICES[R.choices(range(len(DEVICES)), [3, 2, 5, 3, 4, 2])[0]]
        carrier = CARRIERS[0] if d[6] else R.choice(CARRIERS)
        trades = [{"id": i + 1, "side": R.choice(["buy", "sell"]), "symbol": R.choice(SYMBOLS),
                   "quantity": R.choice([5, 10, 15, 20, 25, 40, 50])} for i in range(R.choice([0, 1, 2, 2, 3]))]
        out.append({"id": f"cus_{R.getrandbits(32):08x}", "name": name, "first": name.split()[0], "device": d,
                    "carrier": carrier, "install": str(uuid.UUID(int=R.getrandbits(128), version=4)),
                    "wifi": R.random() < (0.9 if d[6] else 0.7), "habit": ln(1, 0.9), "chip_bias": R.betavariate(2, 2),
                    "adopt_delay": R.expovariate(1 / 3), "trades": trades,
                    "alloc": {"Stocks": stocks, "Bonds": bonds, "Cash": cash, "Real Estate": 100 - stocks - bonds - cash},
                    "pref": {k: v * R.uniform(0.5, 1.5) for k, v in START_FLOWS.items()}})
    return out


def app_version(c, day):
    d = dt.date.fromisoformat(day)
    v = RELEASES[0][0]
    for ver, rel in RELEASES:
        if dt.date.fromisoformat(rel) + dt.timedelta(days=int(c["adopt_delay"])) <= d:
            v = ver
    return v


def alloc(c, day):
    r = random.Random(f"{c['id']}:{day}")  # portfolios drift a little from day to day
    a = {k: max(1, v + r.randint(-2, 2)) for k, v in c["alloc"].items()}
    a[max(a, key=a.get)] += 100 - sum(a.values())
    return a


def bullets(a): return "\n".join(f"- **{k}: {v}%**" for k, v in a.items())


# ----------------------------------------------------------------------------- conversation script
START_FLOWS = {"portfolio": .28, "trades": .18, "transfer": .14, "transfer_direct": .08, "rebalance": .10, "general": .22}
FLOWS = {"portfolio": ["portfolio"], "trades": ["trades_list", "trades_change", "trades_confirm"],
         "transfer": ["transfer_form", "transfer_amount", "transfer_confirm"],
         "transfer_direct": ["transfer_amount", "transfer_confirm"],
         "rebalance": ["rb_start", "rb_risk", "rb_horizon", "rb_leave", "rb_confirm"], "general": ["general"]}
CHIPS = ("Show my portfolio", "Show my pending trades", "Transfer money", "Rebalance my portfolio", "Risk level:", "Time horizon:",
         "Leave alone:", "Leave nothing out")
STEP_INTENT = {"portfolio": "portfolio", "trades_list": "pending trades", "trades_change": "change trade",
               "trades_confirm": "confirm trade", "transfer_form": "transfer form", "transfer_amount": "transfer amount",
               "transfer_confirm": "confirm transfer", "rb_start": "rebalance", "rb_risk": "rebalance: risk",
               "rb_horizon": "rebalance: horizon", "rb_leave": "rebalance: leave", "rb_confirm": "rebalance: confirm",
               "general": "free question"}
OUTCOMES = [("ok", .86), ("slow_but_ok", .06), ("provider_429_retry", .03), ("tool_timeout_recovered", .02),
            ("tool_timeout_failed", .02), ("abandoned", .01)]
GENERAL_Q = [("What is my dividend income this year?", "I can't see dividend history in this chat yet. Your brokerage statement lists dividends by month, and I can show your holdings if that helps."),
             ("How do index funds work?", "An index fund holds the same stocks as a market index, so you own a small slice of the whole market at a low fee. It rarely beats the market, but it rarely lags by much either."),
             ("What's the difference between a Roth and a traditional IRA?", "A traditional IRA may give you a tax deduction now and taxes you on withdrawal. A Roth takes after-tax money now and withdrawals in retirement are generally tax free."),
             ("Is now a good time to buy bonds?", "I can't time the market, and this is a demo with fake data. Bonds add stability and income, and I can show how much of your portfolio they are today."),
             ("what does rebalancing even mean", "Rebalancing means moving money between asset classes so your mix matches the targets you want, for example selling some stocks after a rally to buy bonds."),
             ("How much cash should I keep on hand?", "Many people keep three to six months of expenses outside their investments. Your own number depends on your income and plans.")]


def plan_for(step, c, conv, day):
    chip = R.random() < c["chip_bias"]
    a = alloc(c, day)
    name = f"Sure, {c['first']}. " if R.random() < .2 else ""
    p = {"step": step, "chip": chip, "agent": None, "tool": None, "args": {}, "result": "", "srv": {}}

    def route(agent, user, q, tool=None, args=None, result="", spec="", final="", what="", srv=None):
        p.update(agent=agent, user=user, question=q, tool=tool, args=args or {}, result=result,
                 spec_answer=spec, final_answer=name + final, what=what, srv=srv or {})
        return p

    if step == "portfolio":
        top = max(a, key=a.get)
        return route("portfolio", "Show my portfolio" if chip else R.choice(
            ["How is my money split up right now?", "What do I own?", "Can you show my holdings by asset class?", "show portfolio please"]),
            R.choice(["Can you show me my current portfolio holdings and asset-class breakdown?",
                      "Please give me the customer's current asset allocation.", "Show the customer's holdings by asset class."]),
            "get_portfolio_breakdown", {}, jd([{"asset_class": k, "percent": v} for k, v in a.items()]),
            R.choice([f"Here's your current portfolio breakdown by asset class:\n\n{bullets(a)}\n\nYour largest holding is {top} at {a[top]}%.",
                      f"Great! Your allocation today:\n\n{bullets(a)}\n\nThe donut chart above shows the split."]),
            R.choice([f"Here's your portfolio at a glance:\n\n{bullets(a)}\n\nWould you like to rebalance, make any trades, or transfer funds?",
                      f"{top} is your biggest slice at {a[top]}%. Here is the full picture:\n\n{bullets(a)}"]),
            "load your portfolio")
    if step == "trades_list":
        t = conv["trades"]
        txt = "You have no pending trades." if not t else f"You have {len(t)} pending trade{'s' if len(t) > 1 else ''}: " + \
            ", ".join(f"{x['side']} {x['quantity']} {x['symbol']}" for x in t) + "."
        return route("trades", "Show my pending trades" if chip else R.choice(
            ["any trades waiting?", "What trades are pending?", "Which orders haven't gone through yet?"]),
            "What are my pending trades?", "list_pending_trades", {}, jd(t),
            txt, R.choice([txt + " Tap one to change it.", "Here's what is waiting: " + txt]), "load your pending trades")
    if step == "trades_change":
        t = R.choice(conv["trades"]); newq = max(1, t["quantity"] + R.choice([-10, -5, 5, 10, 15]))
        conv["change"] = (t, newq)
        res = f"Proposed changing {t['side']} {t['symbol']} from {t['quantity']} to {newq} shares. Waiting for the customer to confirm on the card."
        return route("trades", R.choice([f"Change trade {t['id']} to {newq} shares", f"Make my {t['symbol']} order {newq} shares instead",
                                         f"can you set trade {t['id']} to {newq}?"]),
                     f"Change trade {t['id']} to {newq} shares.", "propose_trade_change", {"trade_id": t["id"], "quantity": newq}, res,
                     f"I've proposed changing the {t['symbol']} {t['side']} from {t['quantity']} to {newq} shares. Please tap Confirm on the card.",
                     "I've set that up. Tap Confirm on the card to finish the change.", "change that trade",
                     {"trade.id": t["id"], "trade.change.to_quantity": newq, "trade.change.step": "proposed"})
    if step == "trades_confirm":
        t, newq = conv["change"]
        return route("trades", R.choice(["I confirmed it", "Confirmed", "Yes, confirm the change"]),
                     f"The customer confirmed the change to trade {t['id']}.", "apply_trade_change", {"trade_id": t["id"]},
                     f"Trade {t['id']} now has quantity {newq}.", f"Done. Trade {t['id']} now has quantity {newq}.",
                     R.choice([f"All set. Your {t['symbol']} order is now {newq} shares.", f"Trade {t['id']} is updated to {newq} shares."]),
                     "apply that change", {"trade.id": t["id"], "trade.change.to_quantity": newq, "trade.change.step": "confirmed"})
    if step == "transfer_form":
        return route("transfers", "Transfer money" if chip else R.choice(["I want to move some money", "transfer funds"]),
                     "Show the customer the transfer form.", "propose_transfer", {},
                     "Showed the customer a transfer form. Waiting for them to fill it in.",
                     "The transfer form is open. Choose a direction and an amount.", "Here's the transfer form. Fill in the amount and direction.",
                     "open the transfer form", {"transfer.step": "form"})
    if step == "transfer_amount":
        d = conv.get("tdir") or R.choice(["in", "in", "out"]); amt = R.choice([100, 150, 250, 300, 400, 500, 750, 1000])
        conv["transfer"] = (d, amt)
        word = "Add" if d == "in" else "Withdraw"
        return route("transfers", f"{word} ${amt:,.2f} {'to' if d == 'in' else 'from'} my account.",
                     f"The customer wants to {'add' if d == 'in' else 'withdraw'} ${amt}.", "propose_transfer", {"direction": d, "amount": amt},
                     f"Proposed a {'deposit' if d == 'in' else 'withdrawal'} of ${amt:,.2f}. Waiting for the customer to confirm.",
                     f"I've proposed a {'deposit' if d == 'in' else 'withdrawal'} of ${amt:,.2f}. Please confirm it.",
                     f"Ready when you are: {'deposit' if d == 'in' else 'withdraw'} ${amt:,.2f}. Tap Confirm to send it.",
                     "prepare that transfer", {"transfer.step": "proposed"})
    if step == "transfer_confirm":
        d, amt = conv["transfer"]
        return route("transfers", R.choice(["Confirm", "Yes, go ahead", "Confirmed"]), "The customer confirmed the transfer.",
                     "apply_transfer", {"direction": d, "amount": amt}, f"{'Deposit' if d == 'in' else 'Withdrawal'} of ${amt:,.2f} submitted.",
                     f"Your {'deposit' if d == 'in' else 'withdrawal'} of ${amt:,.2f} was submitted.",
                     R.choice([f"Done. ${amt:,.2f} is on its way.", f"Your transfer of ${amt:,.2f} has been submitted."]),
                     "submit that transfer", {"transfer.step": "confirmed"})
    if step.startswith("rb_"):
        rb = conv.setdefault("rb", {})
        if step == "rb_start":
            return route("rebalance", "Rebalance my portfolio" if chip else R.choice(["I'd like to rebalance", "help me rebalance my portfolio"]),
                         "The customer wants to rebalance.", spec="Happy to help. First, what risk level suits you: conservative, moderate or aggressive?",
                         final="Happy to help you rebalance. What risk level suits you: conservative, moderate or aggressive?", what="start the rebalance")
        if step == "rb_risk":
            rb["risk"] = R.choice(["conservative", "moderate", "moderate", "aggressive"])
            return route("rebalance", f"Risk level: {rb['risk']}", f"Risk level: {rb['risk']}",
                         spec="Thanks. What is your time horizon: under 3 years, 3-5 years, 5-10 years, or 10+ years?",
                         final="Got it. What is your time horizon: under 3 years, 3-5 years, 5-10 years, or 10+ years?", what="continue the rebalance")
        if step == "rb_horizon":
            rb["horizon"] = R.choice(["Under 3 years", "3-5 years", "5-10 years", "10+ years"])
            return route("rebalance", f"Time horizon: {rb['horizon']}", f"Time horizon: {rb['horizon']}",
                         spec="Understood. Is there an asset class you want to leave alone?",
                         final="Understood. Is there an asset class you'd like me to leave alone?", what="continue the rebalance")
        target = {"conservative": (35, 40, 15, 10), "moderate": (55, 25, 10, 10), "aggressive": (75, 10, 5, 10)}[rb.get("risk", "moderate")]
        tgt = dict(zip(a, target))
        if step == "rb_leave":
            rb["leave"] = R.choice(["Stocks", "Bonds", "Cash", "Real Estate", None])
            if rb["leave"]:
                rest = [k for k in a if k != rb["leave"]]
                scale = (100 - a[rb["leave"]]) / sum(tgt[k] for k in rest)
                tgt = {k: round(tgt[k] * scale) if k != rb["leave"] else a[k] for k in a}
                tgt[rest[0]] += 100 - sum(tgt.values())
            rb["target"] = tgt
            moves = ", ".join(f"{k} {a[k]}% -> {tgt[k]}%" for k in a)
            res = f"Proposed rebalance ({rb.get('risk', 'moderate')}, {rb.get('horizon', '5-10 years')}): {moves}."
            return route("rebalance", f"Leave alone: {rb['leave']}" if rb["leave"] else "Leave nothing out",
                         f"Leave alone: {rb['leave'] or 'nothing'}", "propose_rebalance",
                         {"risk": rb.get("risk"), "horizon": rb.get("horizon"), "leave_alone": rb["leave"]}, res,
                         f"Here's the plan: {moves}. Please confirm to apply it.", f"Here's the proposed plan: {moves}. Shall I apply it?", "build a rebalance plan")
        n = sum(1 for k in a if rb.get("target", {}).get(k, a[k]) != a[k])
        return route("rebalance", R.choice(["Yes, rebalance", "Confirm rebalance", "Apply it"]), "The customer confirmed the rebalance.",
                     "apply_rebalance", {"proposal": "latest"}, f"Rebalance applied: {n} trades queued.",
                     f"Rebalance applied. {n} trades are queued.", R.choice([f"Done. {n} trades are queued to rebalance your portfolio.",
                                                                            "Your rebalance is on its way."]), "apply the rebalance")
    q, ans = R.choice(GENERAL_Q)  # general question: the Concierge answers itself
    p.update(user=q, question=None, spec_answer="", final_answer=ans, what="answer that")
    return p


# ----------------------------------------------------------------------------- one turn
def msg_user(t): return {"role": "user", "parts": [{"type": "text", "content": t}]}
def msg_asst(t): return {"role": "assistant", "parts": [{"type": "text", "content": t}]}
def msg_call(i, n, a): return {"role": "assistant", "parts": [{"type": "tool_call", "id": i, "name": n, "arguments": a}]}
def msg_resp(i, r): return {"role": "user", "parts": [{"type": "tool_call_response", "id": i, "response": r}]}
def out_of(m, reason): return [{**m, "finish_reason": reason}]


class Turn:
    def __init__(self, cx, conv, plan, outcome, t0):
        self.cx, self.conv, self.plan, self.outcome, self.t0 = cx, conv, plan, outcome, t0
        self.cutoff = t0 + ms(APP_TIMEOUT_MS)
        self.base = {"gen_ai.conversation.id": conv["id"], "gen_ai.provider.name": PROVIDER,
                     "app.customer.id": conv["cust"]["id"],
                     "app.scenario": "timeout" if outcome.startswith("tool_timeout") else "normal"}
        self.chats = 0

    def chat(self, svc, agent, parent, s, msgs_in, out, reason, overhead, rl=False, stall=False, slow=1.0, system=False):
        """One model call. rl: first attempt gets HTTP 429 and is retried. stall: provider hangs until the caller gives up."""
        tr = tracer(svc)
        out_tok = tok(jd(out))
        in_tok = overhead + tok(jd(msgs_in))
        a = {**self.base, "gen_ai.operation.name": "chat", "gen_ai.agent.name": agent, "gen_ai.request.model": MODEL,
             "gen_ai.response.model": MODEL, "gen_ai.request.stream": True, "gen_ai.input.messages": jd(msgs_in)}
        sp = start(tr, f"chat {MODEL}", CLIENT, parent, s, a)
        if stall:
            e = end(sp, self.cutoff - ms(8), "request aborted by caller", "AbortError")
            return e
        t = s
        if rl:
            a1 = ms(R.uniform(60, 150)); backoff = ms(R.uniform(500, 1500))
            leaf(tr, "POST", CLIENT, sp, s + ms(2), s + ms(2) + a1,
                 {"http.request.method": "POST", "server.address": "api.anthropic.com", "http.response.status_code": 429},
                 "provider rate limit (HTTP 429)", "429")
            t = s + ms(2) + a1 + backoff
            at = ms(R.uniform(15, 40))
            dur = ms(ln(600 + 6 * out_tok, .22) * slow)
            leaf(tr, "POST", CLIENT, sp, t, t + dur - at, {"http.request.method": "POST", "server.address": "api.anthropic.com",
                                                          "http.response.status_code": 200})
            e = t + dur
        else:
            e = s + ms(ln(600 + 6 * out_tok, .22) * slow)
        sp.set_attributes({"gen_ai.output.messages": jd(out), "gen_ai.response.finish_reasons": [reason], "gen_ai.response.id": msg_id(),
                           "gen_ai.usage.input_tokens": in_tok, "gen_ai.usage.output_tokens": out_tok,
                           "gen_ai.usage.cache_read.input_tokens": 0, "gen_ai.usage.cache_creation.input_tokens": 0})
        if reason == "end_turn":
            sp.set_attribute("gen_ai.server.time_to_first_token", round(R.uniform(.3, .7), 2))
        self.chats += 1
        return end(sp, e)

    def run(self, tr_cli, lg_cli, cli_attrs):
        cx, conv, p, outcome, t0 = self.cx, self.conv, self.plan, self.outcome, self.t0
        c, conn = conv["cust"], conv["conn"]
        net = lambda: ms(R.uniform(15, 70) if conn == "wifi" else R.uniform(40, 180))
        has_tool = bool(p["tool"])
        abandoned = outcome == "abandoned"
        failed = outcome == "tool_timeout_failed" and has_tool
        timeout = outcome.startswith("tool_timeout") and has_tool
        keys = ["conc1"] + (["spec1"] if p["agent"] else []) + (["spec2"] if has_tool else []) + (["conc2"] if p["agent"] else [])
        rl_key = R.choice(keys) if outcome == "provider_429_retry" else None
        slow_chat = 4.0 if outcome == "slow_but_ok" and not has_tool else 1.0
        cli = start(tr_cli, "POST", CLIENT, None, t0, cli_attrs)
        log(lg_cli, t0, "chat message sent", SeverityNumber.INFO, {"app.screen.name": "MainActivity"}, cli)
        api_tr = tracer("concierge-api")
        api = start(api_tr, "POST /chat", SERVER, cli, t0 + net(), {**self.base, "http.request.method": "POST", "http.route": "/chat", "url.path": "/chat"})
        t = api.start_time
        for nm, lo, hi in (("auth.verify_token", 3, 12), ("session.load", 5, 20), ("request.validate", 1, 3)):
            d = ms(R.uniform(lo, hi))
            leaf(api_tr, nm, INTERNAL, api, t, t + d, {"app.customer.id": c["id"]})
            t += d
        t += ms(R.uniform(1, 3))
        orch = "concierge-orchestrator"
        conc = start(tracer(orch), "invoke_agent Concierge", INTERNAL, api, t, {
            **self.base, "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "Concierge", "gen_ai.request.model": MODEL,
            "gen_ai.input.messages": jd([msg_user(p["user"])]), "gen_ai.system_instructions": jd([{"type": "text", "content": SYSTEM["Concierge"]}])})
        hist = conv["hist"]
        user = msg_user(p["user"])
        conc_over = 960
        err = None  # (message, type) once an error is travelling up
        answer = p["final_answer"]
        spans_up = [conc]  # error/ends propagate: innermost ... outermost, each ended just after its child

        if not p["agent"]:
            t = self.chat(orch, "Concierge", conc, t, hist + [user], out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over,
                          rl_key == "conc1", abandoned, slow_chat)
        else:
            ask_name = AGENTS[p["agent"]][2]
            call_id = toolu()
            call = msg_call(call_id, ask_name, {"question": p["question"]})
            t = self.chat(orch, "Concierge", conc, t, hist + [user], out_of(call, "tool_use"), "tool_use", conc_over,
                          rl_key == "conc1", abandoned)
            if not abandoned:
                aname, sname, _ = AGENTS[p["agent"]]
                t += ms(1)
                ask = start(tracer(orch), f"execute_tool {ask_name}", INTERNAL, conc, t, {
                    **self.base, "gen_ai.operation.name": "execute_tool", "gen_ai.agent.name": "Concierge", "gen_ai.tool.name": ask_name,
                    "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": jd({"question": p["question"]})})
                spec = start(tracer(sname), f"invoke_agent {aname}", INTERNAL, ask, t, {
                    **self.base, "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": aname, "gen_ai.request.model": MODEL,
                    "gen_ai.input.messages": jd([msg_user(p["question"])])})
                spans_up = [spec, ask, conc]
                spec_over = 620
                if not has_tool:
                    t = self.chat(sname, aname, spec, t, [msg_user(p["question"])], out_of(msg_asst(p["spec_answer"]), "end_turn"),
                                  "end_turn", spec_over, rl_key == "spec1", slow=slow_chat)
                else:
                    tcall_id = toolu()
                    tcall = msg_call(tcall_id, p["tool"], p["args"])
                    t = self.chat(sname, aname, spec, t, [msg_user(p["question"])], out_of(tcall, "tool_use"), "tool_use", spec_over, rl_key == "spec1")
                    t += ms(1)
                    t, terr = self.tool(sname, aname, spec, t, tcall_id, timeout)
                    if terr and failed:
                        err = terr
                    else:
                        result = terr[0] if terr else p["result"]
                        sa = p["spec_answer"] if not terr else f"Sorry, I couldn't {p['what']} just now. The request timed out, so please try again in a moment."
                        answer = p["final_answer"] if not terr else f"Sorry, I couldn't {p['what']} right now. Please try again in a moment."
                        p["spec_answer"], p["final_answer"] = sa, answer
                        t = self.chat(sname, aname, spec, t, [msg_user(p["question"]), tcall, msg_resp(tcall_id, result)],
                                      out_of(msg_asst(sa), "end_turn"), "end_turn", spec_over, rl_key == "spec2")
                if not err:
                    spec.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(p["spec_answer"]), "end_turn")))
                    ask.set_attributes({"gen_ai.tool.call.result": p["spec_answer"]})
                    end(spec, t); end(ask, t)
                    t = self.chat(orch, "Concierge", conc, t + ms(1), hist + [user, call, msg_resp(call_id, p["spec_answer"])],
                                  out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over, rl_key == "conc2")
        # close the chain
        if abandoned:
            e = self.cutoff - ms(6)
            end(conc, e, "request cancelled by client", "CancelledError")
            e = self.cutoff - ms(4)
            end(api, e, "client closed request", "ClientClosedRequest")
            cerr = ("timeout", "java.net.SocketTimeoutException")
            e = self.cutoff
        else:
            if err:  # error from the tool bubbles up through the specialist, the ask_ tool, the Concierge
                for sp in spans_up:
                    t += ms(R.uniform(1, 3))
                    end(sp, t, err[0], err[1])
            else:
                conc.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(answer), "end_turn")))
                t += ms(R.uniform(1, 3)); end(conc, t)
            t += ms(R.uniform(1, 4))
            end(api, t, *(("Backend reported an error", "ToolTimeoutError") if err else ()))
            e = t + net() + ms(R.uniform(15, 60))
            cerr = ('Backend reported an error: {"message":"Something went wrong…","type":"ToolTimeoutError"}', "java.io.IOException") if err else None
        if cerr:
            cli.set_attribute("error.type", cerr[1])
            cli.set_status(Status(StatusCode.ERROR, cerr[0]))
            cli.add_event("exception", {"exception.type": "java.io.IOException" if err else cerr[1], "exception.message": cerr[0]}, timestamp=e)
            log(lg_cli, e, "chat request failed: IOException", SeverityNumber.ERROR, {"app.screen.name": "MainActivity"}, cli)
        else:
            cli.set_attribute("http.response.status_code", 200)
            log(lg_cli, e, "chat reply complete", SeverityNumber.INFO, {"app.screen.name": "MainActivity"}, cli)
        end(cli, e)
        self.client, self.agent_span, self.client_end, self.error = cli, conc, e, bool(cerr)
        self.answered = not cerr
        return self

    def tool(self, sname, aname, spec, s, call_id, timeout):
        """execute_tool in the specialist -> CLIENT call -> tool backend SERVER span -> DB span. Returns (end, error)."""
        p, outcome = self.plan, self.outcome
        svc, method, route_, op, table, stmt, median = TOOLS[p["tool"]]
        if timeout:
            d = ms(TOOL_LIMIT_MS + R.uniform(5, 25))
        elif outcome == "slow_but_ok":
            d = ms(R.uniform(2000, 6000))
        else:
            d = ms(max(4, ln(median, .5)))
        e = s + d
        o = lambda x: min(ms(x), d // 25)  # small offsets, shrunk for very short calls
        tool_sp = start(tracer(sname), f"execute_tool {p['tool']}", INTERNAL, spec, s, {
            **self.base, "gen_ai.operation.name": "execute_tool", "gen_ai.agent.name": aname, "gen_ai.tool.name": p["tool"],
            "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": jd(p["args"])})
        http = start(tracer(sname), method, CLIENT, tool_sp, s + o(.5), {"http.request.method": method, "http.route": route_, "server.address": svc})
        srv = start(tracer(svc), f"{method} {route_}", SERVER, http, s + o(1), {"http.request.method": method, "http.route": route_,
                                                                                "app.customer.id": self.conv["cust"]["id"], **p["srv"]})
        srv_e = e - (o(6) if timeout else o(1.5))
        db_e = srv_e - o(1)
        db_attrs = {"db.system.name": "postgresql", "db.operation.name": op, "db.collection.name": table, "db.query.text": stmt}
        if timeout:
            leaf(tracer(svc), f"{op} {table}", CLIENT, srv, srv.start_time + o(.5), db_e, db_attrs, "statement canceled: query exceeded the tool time limit", "QueryCanceled")
            srv.set_attribute("http.response.status_code", 503)
            end(srv, srv_e, "dependency too slow: database statement canceled", "DependencyTimeout")
            end(http, e - o(.2), "no response within tool limit", "ToolTimeoutError")
            msg = f"ToolTimeoutError: tool {p['tool']} did not finish within {TOOL_LIMIT_MS} ms"
            tool_sp.set_attribute("gen_ai.tool.call.arguments", jd(p["args"]))
            end(tool_sp, e, msg, "ToolTimeoutError")
            return e, (msg, "ToolTimeoutError")
        leaf(tracer(svc), f"{op} {table}", CLIENT, srv, srv.start_time + o(.5), db_e, db_attrs)
        srv.set_attribute("http.response.status_code", 200)
        end(srv, srv_e)
        http.set_attribute("http.response.status_code", 200); end(http, e - o(.2))
        tool_sp.set_attribute("gen_ai.tool.call.result", p["result"])
        end(tool_sp, e)
        return e, None


# ----------------------------------------------------------------------------- conversations
EVAL_JUDGE = {"evaluation.judge.type": "llm", "evaluation.judge.model": "claude-sonnet-4-5"}


def emit_evals(turn):
    """Three evaluation records a few seconds after the Concierge run. No gen_ai.operation.name (README pitfall 1)."""
    o, p = turn.outcome, turn.plan
    ok = lambda lo, hi: round(R.uniform(lo, hi), 2)
    if o == "tool_timeout_failed" and p["tool"]:
        comp, rel, hal = ok(0, .2), ok(.8, .95), 0.0
    elif o == "tool_timeout_recovered" and p["tool"]:
        comp, rel, hal = ok(.3, .5), ok(.8, .95), 0.0
    else:
        comp, rel, hal = ok(.85, 1), ok(.85, 1), (ok(.4, .7) if (R.random() < .08 and not p["agent"]) else 0.0)
    why = {"completeness": f"The agent {'completed' if comp >= .7 else 'did not complete'} the request ({p['step']}). Outcome: {o}.",
           "relevance": f"Routing and tool choice {'match' if rel >= .7 else 'drift from'} the request: {p['agent'] or 'answered directly'}.",
           "hallucination": "No unsupported claims." if hal <= .2 else "The answer states generic figures not grounded in any tool result."}
    t = turn.agent_span.end_time + ms(R.uniform(2000, 8000))
    ctx = turn.agent_span.get_span_context()
    lg = logger_for({"service.name": "concierge-evals", "service.version": BACKEND_VERSION, "deployment.environment.name": "production"},
                    "concierge.evaluations")
    for nm, v in (("completeness", comp), ("relevance", rel), ("hallucination", hal)):
        good = v <= .2 if nm == "hallucination" else v >= .7
        a = {"event.name": "gen_ai.evaluation.result", "gen_ai.conversation.id": turn.conv["id"], "gen_ai.agent.name": "Concierge",
             "gen_ai.provider.name": PROVIDER, "gen_ai.request.model": MODEL, "gen_ai.evaluation.name": nm,
             "gen_ai.evaluation.score.value": v, "gen_ai.evaluation.score.label": "pass" if good else "fail",
             "gen_ai.evaluation.explanation": why[nm], **EVAL_JUDGE}
        lg.emit(LogRecord(timestamp=t, observed_timestamp=t, trace_id=ctx.trace_id, span_id=ctx.span_id,
                          trace_flags=TraceFlags(TraceFlags.SAMPLED), event_name="gen_ai.evaluation.result",
                          severity_number=SeverityNumber.INFO, severity_text="INFO", body=f"{nm}: {a['gen_ai.evaluation.score.label']} ({v})", attributes=a))


def build_conv(c, t_start):
    day = cm.fmt_utc(t_start)[:10]
    dev = c["device"]
    ver = app_version(c, day)
    conn = "wifi" if (c["wifi"] and R.random() < .95) else "cell"
    session = hexid(32)
    conv = {"id": str(uuid.UUID(int=R.getrandbits(128), version=4)), "cust": c, "conn": conn, "hist": [], "trades": copy.deepcopy(c["trades"]), "turns": []}
    res = {"service.name": "concierge-android", "service.version": ver, "deployment.environment.name": "production",
           "session.id": session, "app.installation.id": c["install"], "device.manufacturer": dev[0], "device.model.name": dev[1],
           "device.model.identifier": dev[2], "os.name": "Android", "os.type": "linux", "os.version": dev[3], "android.os.api_level": dev[4],
           "os.build_id": dev[5], "network.carrier.name": c["carrier"][0], "network.carrier.mcc": c["carrier"][1],
           "network.carrier.mnc": c["carrier"][2], "network.carrier.icc": "us", "network.connection.type": conn}
    prov = TracerProvider(resource=_res(res), id_generator=Ids())
    prov.add_span_processor(SimpleSpanProcessor(SPANS))
    tr, lg = tracer("concierge-android", prov), logger_for(res, "concierge-android")
    scr = {"app.screen.name": "MainActivity"}
    url = "http://10.0.2.2:8080/chat" if dev[6] else "https://concierge.fakeco.example/chat"
    cli_attrs = {**scr, "http.request.method": "POST", "url.full": url}
    # app launch, then the first tap a few seconds later
    boot = leaf(tr, "AppStart", INTERNAL, None, t_start, t_start + ms(ln(220, .3)), {"start.type": "cold"})
    log(lg, t_start, "", SeverityNumber.INFO, {"event.name": "session.start", **scr})
    t = boot + ms(R.uniform(2500, 9000))
    # script: flows chained until enough steps
    n = R.choices(range(1, 7), [.18, .34, .30, .10, .05, .03])[0]
    weights = dict(c["pref"])
    if not c["trades"]:
        weights["trades"] *= .3
    steps = []
    while len(steps) < n:
        f = R.choices(list(weights), list(weights.values()))[0]
        fl = FLOWS[f] if (f != "trades" or c["trades"]) else FLOWS[f][:1]
        steps += fl
        if f == "transfer_direct":
            conv["tdir"] = None
    steps = steps[:n]
    i = 0
    while i < len(steps):
        step = steps[i]
        plan = plan_for(step, c, conv, day)
        o = R.choices([x[0] for x in OUTCOMES], [x[1] for x in OUTCOMES])[0]
        if o.startswith("tool_timeout") and not plan["tool"]:
            o = "ok"  # a timeout needs a tool call
        turn = Turn({}, conv, plan, o, t).run(tr, lg, cli_attrs)
        if o != "abandoned":
            emit_evals(turn)
        conv["turns"].append((t, turn.client_end, STEP_INTENT[step], "chip" if plan["user"].startswith(CHIPS) else "text", o,
                              plan["user"], plan["final_answer"] if turn.answered else ""))
        if turn.answered:
            conv["hist"] += [msg_user(plan["user"]), msg_asst(plan["final_answer"])]
        # feedback tap
        if turn.answered and R.random() < (.05 if o == "ok" else .3):
            down = R.random() < (.2 if o == "ok" else .8)
            ft = turn.client_end + ms(R.uniform(2000, 20000))
            log(lg, ft, "", SeverityNumber.UNSPECIFIED, {"event.name": "gen_ai.evaluation.result", **scr, "gen_ai.conversation.id": conv["id"],
                "gen_ai.evaluation.name": "user_feedback", "gen_ai.evaluation.score.label": "down" if down else "up",
                "gen_ai.evaluation.score.value": 0 if down else 1, "app.feedback.tapped_at_unix_nano": ft}, turn.client)
        if o == "abandoned" or (turn.error and R.random() < .5):
            break  # the user leaves
        if not turn.error:
            i += 1  # after an error the user retries the same step
        t = turn.client_end + ms(min(90, max(5, ln(18, .7))) * 1000)
    return conv


def hour_weights():
    w = [.1, .06, .04, .03, .04, .1, .3, .6, .9, 1.0, 1.0, .95, .85, .9, 1.0, .95, .9, .85, .8, .7, .5, .35, .25, .15]
    return [x / sum(w) for x in w]  # US Eastern hour of day: daytime peak, lunch dip


def schedule(start, endt, per_day):
    """Conversation start times: weekday/weekend level, Eastern daytime shape, day-to-day noise, Poisson counts per 10 min."""
    et, hw, out, slot = ZoneInfo("America/New_York"), hour_weights(), [], 10 * cm.MIN
    day_f = {}
    t = start
    while t < endt - 15 * cm.MIN:  # leave room for the last conversation to finish inside the window
        local = dt.datetime.fromtimestamp(t / 1e9, et)
        key = local.date()
        if key not in day_f:
            level = {5: .55, 6: .5, 0: 1.05, 4: .9}.get(key.weekday(), 1.0)
            day_f[key] = level * math.exp(R.gauss(0, .12))
        lam = per_day * day_f[key] * hw[local.hour] / 6
        n = max(0, round(R.gauss(lam, math.sqrt(lam)))) if lam > 20 else sum(1 for _ in range(60) if R.random() < lam / 60)
        out += [t + R.randrange(slot) for _ in range(n)]
        t += slot
    return sorted(out)


def generate(start, endt, per_day, seed, ncust=300, min_turns=0):
    global R, RUN_ID, _providers
    R = random.Random(seed)
    _providers = {}
    SPANS.clear(); LOGS.clear()
    customers = make_customers(ncust)
    times = schedule(start, endt, per_day)
    convs = []
    while True:
        for ts in times:
            c = R.choices(customers, [x["habit"] for x in customers])[0]
            convs.append(build_conv(c, ts))
        if sum(len(v["turns"]) for v in convs) >= min_turns:
            return convs
        times = schedule(start, endt, per_day)  # self-test only: keep going until enough turns


# ----------------------------------------------------------------------------- validator (O3)
def norm_span(s):
    ctx = s.get_span_context()
    return {"tid": ctx.trace_id, "sid": ctx.span_id, "pid": s.parent.span_id if s.parent else None, "name": s.name,
            "svc": s.resource.attributes["service.name"], "start": s.start_time, "end": s.end_time,
            "a": dict(s.attributes), "err": s.status.status_code == StatusCode.ERROR}


def norm_log(r):
    r = getattr(r, "log_record", r)
    return {"a": dict(r.attributes), "body": r.body}


def validate(spans, logs, lo, hi):
    """spans: list of dicts from norm_span. Returns error strings, each starting with its rule id."""
    errs, by_trace = [], defaultdict(list)
    for s in spans:
        by_trace[s["tid"]].append(s)
        if s["end"] is None:
            errs.append(f"R1 {s['name']}: no end time")
        elif s["end"] < s["start"] or s["end"] - s["start"] > 10 * cm.MIN:
            errs.append(f"R1 {s['name']}: bad duration {(s['end'] - s['start']) / MS:.0f} ms")
        elif s["start"] < lo or s["end"] > hi:
            errs.append(f"R1 {s['name']}: outside window")
    if errs:
        return errs
    roots = {}
    for tid, ss in by_trace.items():
        by = {s["sid"]: s for s in ss}
        kids = defaultdict(list)
        for s in ss:
            if s["pid"] is not None:
                kids[s["pid"]].append(s)
                par = by.get(s["pid"])
                if par is None:
                    errs.append(f"R2 {s['name']}: parent missing")
                elif s["start"] < par["start"] or s["end"] > par["end"]:
                    errs.append(f"R2 {s['name']} is outside parent {par['name']}")
            else:
                roots[tid] = s
        root = roots.get(tid)

        def up(s):
            while s and s["pid"] in by:
                s = by[s["pid"]]; yield s
        agents = defaultdict(list)
        for s in ss:
            if s["name"].startswith("invoke_agent"):
                ks = kids[s["sid"]]
                if ks and s["end"] - max(k["end"] for k in ks) > ms(50):
                    errs.append(f"R3 {s['name']} ends >50 ms after its last child")
                if root and s["end"] - s["start"] > root["end"] - root["start"]:
                    errs.append(f"R3 {s['name']} is longer than its root span")
                agents[s["a"].get("gen_ai.agent.name")].append(s)
            if s["name"].startswith("execute_tool") and s["a"].get("error.type") == "ToolTimeoutError" and \
                    not s["a"]["gen_ai.tool.name"].startswith("ask_"):
                d = (s["end"] - s["start"]) / MS
                if abs(d - TOOL_LIMIT_MS) > TOOL_LIMIT_MS * .05:
                    errs.append(f"R5 timeout span {s['name']} lasts {d:.0f} ms")
                anc = {x["sid"] for x in up(s)}
                for o in ss:
                    if o is s or o["sid"] in anc or s in list(up(o)):
                        continue
                    if s["start"] < o["start"] < s["end"]:
                        errs.append(f"R5 {o['name']} starts before timeout {s['name']} ends")
        for ag, lst in agents.items():
            lst.sort(key=lambda x: x["start"])
            for a, b in zip(lst, lst[1:]):
                if b["start"] < a["end"] or not b["a"].get("app.retry"):
                    errs.append(f"R4 duplicate invoke_agent {ag} in one trace")
    # R6: consecutive turns of one conversation (client root to client root)
    conv = defaultdict(list)
    for tid, ss in by_trace.items():
        for s in ss:
            if s["name"] == "invoke_agent Concierge" and roots.get(tid):
                conv[s["a"]["gen_ai.conversation.id"]].append(roots[tid])
    for cid, rs in conv.items():
        rs.sort(key=lambda x: x["start"])
        for a, b in zip(rs, rs[1:]):
            if b["start"] < a["end"]:
                errs.append(f"R6 conversation {cid[:8]} turns overlap")
            if b["start"] - a["end"] > 5 * cm.MIN:
                errs.append(f"R6 conversation {cid[:8]} idle gap {(b['start'] - a['end']) / cm.MIN:.1f} min")
    for r in logs:
        if r["a"].get("gen_ai.operation.name") in ("invoke_agent", "chat", "execute_tool"):
            errs.append("R7 log record carries gen_ai.operation.name=" + r["a"]["gen_ai.operation.name"])
    for x in [s["a"] for s in spans] + [r["a"] for r in logs] + [{"b": r["body"]} for r in logs]:
        if "moov" in json.dumps(x, default=str).lower():
            errs.append("R8 forbidden word in telemetry")
    return errs


def collect():
    return [norm_span(s) for s in SPANS.get_finished_spans()], [norm_log(r) for r in LOGS.get_finished_logs()]


def self_test():
    start = cm.parse_utc("2026-10-10T12:00Z")
    convs = generate(start, start + 6 * 60 * cm.MIN, 400, 7, min_turns=1000)
    spans, logs = collect()
    lo, hi = start, start + 6 * 60 * cm.MIN
    turns = sum(len(c["turns"]) for c in convs)
    errs = validate(spans, logs, lo, hi)
    print(f"{turns} turns, {len(spans)} spans, {len(logs)} log records: {'PASS' if not errs else 'FAIL'}")
    for e in errs[:10]:
        print("  ", e)
    ok = not errs
    ms_ = lambda n: n * MS

    def case(rule, mutate, pick):
        nonlocal ok
        sp = copy.deepcopy(spans); lg = copy.deepcopy(logs)
        if not mutate(sp, lg, pick(sp)):
            print(f"  {rule}: no suitable trace found"); ok = False; return
        got = validate(sp, lg, lo, hi)
        hit = any(e.startswith(rule) for e in got)
        print(f"  {rule} broken span is {'caught' if hit else 'MISSED'}: {next((e for e in got if e.startswith(rule)), '')}")
        ok &= hit
    by_name = lambda sp, n, f=lambda s: True: next((s for s in sp if s["name"].startswith(n) and f(s)), None)
    timeout_sp = lambda sp: by_name(sp, "execute_tool ", lambda s: s["a"].get("error.type") == "ToolTimeoutError" and not s["a"]["gen_ai.tool.name"].startswith("ask_"))
    siblings = lambda sp, s: [x for x in sp if x["tid"] == s["tid"]]

    def m_noend(sp, lg, s): s["end"] = None; return True
    def m_neg(sp, lg, s): s["end"] = s["start"] - 1; return True
    def m_child(sp, lg, s):
        p = next(x for x in sp if x["sid"] == s["pid"]); s["end"] = p["end"] + ms_(1); return True
    def m_late(sp, lg, s): s["end"] += ms_(120); return True
    def m_long(sp, lg, s):
        r = next(x for x in siblings(sp, s) if x["pid"] is None); r["end"] = r["start"] + ms_(100); return True
    def m_dup(sp, lg, s): d = copy.deepcopy(s); d["sid"] += 1; sp.append(d); return True
    def m_dur(sp, lg, s):
        s["end"] = s["start"] + ms_(5000)
        return True
    def m_after(sp, lg, s):
        nxt = next((x for x in siblings(sp, s) if x["name"].startswith("chat") and x["start"] >= s["end"]), None)
        if not nxt: return False
        nxt["start"] = s["end"] - ms_(200); return True
    def m_gap(sp, lg, s):
        cid = s["a"]["gen_ai.conversation.id"]
        later = [x for x in sp if x["name"] == "invoke_agent Concierge" and x["a"]["gen_ai.conversation.id"] == cid]
        if len(later) < 2: return False
        later.sort(key=lambda x: x["start"])
        for x in sp:
            if x["tid"] == later[1]["tid"]:
                x["start"] += 6 * cm.MIN; x["end"] += 6 * cm.MIN
        return True
    def m_overlap(sp, lg, s):
        cid = s["a"]["gen_ai.conversation.id"]
        tids = sorted({x["tid"] for x in sp if x["name"] == "invoke_agent Concierge" and x["a"]["gen_ai.conversation.id"] == cid},
                      key=lambda t: min(x["start"] for x in sp if x["tid"] == t))
        if len(tids) < 2: return False
        first_end = max(x["end"] for x in sp if x["tid"] == tids[0])
        shift = min(x["start"] for x in sp if x["tid"] == tids[1]) - first_end + ms_(1000)
        for x in sp:
            if x["tid"] == tids[1]:
                x["start"] -= shift; x["end"] -= shift
        return True
    def m_log(sp, lg, s): lg.append({"a": {"gen_ai.operation.name": "invoke_agent"}, "body": ""}); return True
    def m_moov(sp, lg, s): s["a"]["note"] = "Moov"; return True
    case("R1", m_noend, lambda sp: by_name(sp, "chat"))
    case("R1", m_neg, lambda sp: by_name(sp, "chat"))
    case("R2", m_child, lambda sp: by_name(sp, "chat"))
    case("R3", m_late, lambda sp: by_name(sp, "invoke_agent PortfolioSpecialist"))
    case("R3", m_long, lambda sp: by_name(sp, "invoke_agent Concierge"))
    case("R4", m_dup, lambda sp: by_name(sp, "invoke_agent Concierge"))
    case("R5", m_dur, timeout_sp)
    case("R5", m_after, timeout_sp)
    case("R6", m_gap, lambda sp: next((s for s in sp if s["name"] == "invoke_agent Concierge" and sum(
        1 for x in sp if x["name"] == "invoke_agent Concierge" and x["a"]["gen_ai.conversation.id"] == s["a"]["gen_ai.conversation.id"]) > 1), None))
    case("R6", m_overlap, lambda sp: next((s for s in sp if s["name"] == "invoke_agent Concierge" and sum(
        1 for x in sp if x["name"] == "invoke_agent Concierge" and x["a"]["gen_ai.conversation.id"] == s["a"]["gen_ai.conversation.id"]) > 1), None))
    case("R7", m_log, lambda sp: sp[0])
    case("R8", m_moov, lambda sp: sp[0])
    print("SELF-TEST", "PASS" if ok else "FAIL")
    return ok


# ----------------------------------------------------------------------------- main
def report(convs, spans, start, endt):
    print(f"\nconversations: {len(convs)}  turns: {sum(len(c['turns']) for c in convs)}  spans: {len(spans)}  log records: {len(LOGS.get_finished_logs())}")
    print("spans by service:", dict(Counter(s['svc'] for s in spans).most_common()))
    print("turn outcomes:", dict(Counter(t[4] for c in convs for t in c['turns']).most_common()))
    print("conversations per day (UTC):", dict(sorted(Counter(cm.fmt_utc(c['turns'][0][0])[:10] for c in convs).items())))
    allt = [t for c in convs for t in c["turns"]]
    print(f"distinct user messages: {len({t[5] for t in allt})}/{len(allt)}   distinct answers: {len({t[6] for t in allt if t[6]})}/{len([t for t in allt if t[6]])}")
    print("\nfirst 20 conversations (turn, start, intent, input, outcome, duration):")
    for c in convs[:20]:
        cu = c["cust"]
        print(f"- {c['id'][:8]} {cu['name']}, {cu['device'][1]}, {c['conn']}")
        for i, (s, e, intent, kind, o, user, _) in enumerate(c["turns"], 1):
            print(f"    t{i} {cm.fmt_utc(s)[11:]} {intent:<18} {kind:<4} {o:<24} {(e - s) / 1e9:5.1f}s  {user[:48]!r}")


def overlaps(env, a, b):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs.log")
    for line in open(path):
        if f"env={env} " in line and "window=" in line:
            w = line.split("window=")[1].split()[0]
            s, e = (cm.parse_utc(x) for x in w.split(".."))
            if a < e and s < b:
                return w
    return None


def send(env, key, convs):
    base = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "https://api.honeycomb.io").rstrip("/")
    hdr = {"x-honeycomb-team": key}
    te, le = OTLPSpanExporter(endpoint=base + "/v1/traces", headers=hdr), OTLPLogExporter(endpoint=base + "/v1/logs", headers=hdr)
    sp, lg = SPANS.get_finished_spans(), LOGS.get_finished_logs()
    for i in range(0, len(sp), 500):
        te.export(sp[i:i + 500])
    for i in range(0, len(lg), 500):
        le.export(lg[i:i + 500])
    te.shutdown(); le.shutdown()


def main():
    global RUN_ID
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", help="UTC start, e.g. 2026-10-18T14:00Z")
    ap.add_argument("--hours", type=float, default=6)
    ap.add_argument("--per-day", type=float, default=150, help="conversations on an average weekday")
    ap.add_argument("--customers", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--env-name", help="Honeycomb environment name that SIM_HONEYCOMB_API_KEY belongs to (recorded in runs.log)")
    ap.add_argument("--dry-run", action="store_true", help="build and check everything, send nothing")
    ap.add_argument("--self-test", action="store_true", help="check the validator on 1,000 generated turns and on deliberately broken spans")
    a = ap.parse_args()
    RUN_ID = cm.new_run_id()
    if a.self_test:
        raise SystemExit(0 if self_test() else 1)
    if not a.start:
        ap.error("--start is required")
    start = cm.parse_utc(a.start)
    endt = start + int(a.hours * 60 * cm.MIN)
    if endt > time.time_ns() - 60 * cm.MIN:
        raise SystemExit(f"End {cm.fmt_utc(endt)} is less than 1 h before now. Pick an earlier start.")
    if not a.dry_run:
        key = os.environ.get("SIM_HONEYCOMB_API_KEY")
        if not (a.env_name and key):
            raise SystemExit("Sending needs --env-name and SIM_HONEYCOMB_API_KEY in .env (or use --dry-run).")
        if a.env_name == "trading-system-app":
            raise SystemExit("Never send simulated data to trading-system-app.")
        w = overlaps(a.env_name, start, endt)
        if w:
            raise SystemExit(f"Window overlaps a run already in runs.log for env {a.env_name}: {w}")
    print(f"window {cm.fmt_utc(start)} -> {cm.fmt_utc(endt)}  run.id {RUN_ID}")
    convs = generate(start, endt, a.per_day, a.seed, a.customers)
    spans, logs = collect()
    errs = validate(spans, logs, start, endt)
    report(convs, spans, start, endt)
    if errs:
        print(f"\nVALIDATION FAILED ({len(errs)}):")
        for e in errs[:20]:
            print("  ", e)
        raise SystemExit(1)
    print("\nvalidation passed (rules R1-R8)")
    if a.dry_run:
        return
    send(a.env_name, key, convs)
    summary = f"run_id={RUN_ID} env={a.env_name} conversations={len(convs)} spans={len(spans)} window={cm.fmt_utc(start)}..{cm.fmt_utc(endt)}"
    print(summary)
    cm.log_run("concierge-sim", summary)


RUN_ID = "run-unset"
if __name__ == "__main__":
    main()
