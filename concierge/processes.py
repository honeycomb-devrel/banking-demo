"""Back-office process traces (issue #35): what the broker does behind the confirm tools, and around the card account.

Each builder makes ONE trace and returns an `Out` (SimpleNamespace). A queue process takes a message `m` that a worker picked up at `st` (ns) after
`wait` ns in the queue. Every span has an explicit start and end time. Everything random comes from BO, the back-office source, never from R, so the
conversations are the same with or without the back office. Spans are made with `tracer(svc, bo=True)`: ids come from BO, and they go to SINK, which
backoffice.py uses to keep a trace only if it fits the window.
"""
import datetime as dt, math
from zoneinfo import ZoneInfo
from types import SimpleNamespace as NS
from opentelemetry.trace import Link

from . import beats
from .runtime import BO, CLIENT, CONSUMER, INTERNAL, MS, PRODUCER, SERVER, end, ms, start, tracer

ET = ZoneInfo("America/New_York")
MSG = {"messaging.system": "kafka"}
MAX_ATTEMPTS = 3                 # a message whose third attempt fails goes to the dead-letter queue
VENUE_TIMEOUT_MS = 6000
VENUES = [("XNYS", .5), ("XNAS", .4), ("ARCX", .1)]


def regular_hours(t):
    """True during US regular trading hours (Eastern, weekdays 9:30-16:00); `t` in epoch ns."""
    local = dt.datetime.fromtimestamp(t / 1e9, ET)
    return local.weekday() < 5 and dt.time(9, 30) <= local.time() < dt.time(16, 0)


def dur(median, sigma=.4): return ms(median * math.exp(BO.gauss(0, sigma)))
def hx(n): return f"{BO.getrandbits(n * 4):0{n}x}"


def ids(tk):
    a = {"account.id": tk["account"], "customer.id": tk["cust"]["id"]}
    if tk.get("id"):
        a["ticket.id"] = tk["id"]
    elif tk.get("parent"):
        a["ticket.parent_id"] = tk["parent"]   # work that a ticket caused (a leg of a rebalance, an ACH return)
    return a


class Tr:
    """One back-office trace under construction. `base` goes on every span of it."""
    def __init__(self, process, base): self.base = {"bo.process": process, **base}

    def open(self, svc, name, kind, parent, s, attrs=None, links=None):
        return start(tracer(svc, bo=True), name, kind, parent, s, {**self.base, **(attrs or {})}, links)

    def span(self, svc, name, kind, parent, s, e, attrs=None, err=None, etype=None):
        return end(self.open(svc, name, kind, parent, s, attrs), e, err, etype)

    def db(self, svc, parent, s, op, table, median, d=None, **attrs):
        """A DB call from s; returns its end."""
        return self.span(svc, f"{op} {table}", CLIENT, parent, s, s + (dur(median, .5) if d is None else d),
                         {"db.system.name": "postgresql", "db.operation.name": op, "db.collection.name": table, **attrs})

    def serve(self, svc, name, parent, s, op, table, median, attrs=None, d=None):
        """A SERVER handler whose work is one DB call. Returns its end. It takes 2 ms more than the call."""
        sp = self.open(svc, name, SERVER, parent, s, attrs)
        return end(sp, self.db(svc, sp, s + ms(1), op, table, median, d) + ms(1))

    def publish(self, svc, parent, s, queue, attrs=None):
        """Put a message on a queue. Returns (end, span context): the context is what the consumer's trace links to."""
        sp = self.open(svc, f"publish {queue}", PRODUCER, parent, s, {**MSG, "messaging.destination.name": queue, "messaging.operation.type": "publish",
                                                                      "messaging.message.id": f"msg-{hx(12)}", **(attrs or {})})
        return end(sp, s + dur(3, .3)), sp.get_span_context()

    def consume(self, m, svc, st, wait, depth):
        a = {**MSG, "messaging.destination.name": m.queue, "messaging.operation.type": "process", "messaging.consumer.group.name": f"{svc}-workers",
             "messaging.destination.partition.id": m.tk["partition"], "queue.attempt": m.attempt, "queue.depth_at_enqueue": depth}
        if wait is not None:  # the time since the message was put on the queue (the producer span's end)
            a["queue.wait_ms"] = round(wait / MS, 3)
        if m.attempt > 1 and not m.replay:
            a["queue.retry_backoff_ms"] = round((m.ready - m.enq) / MS, 3)
        if m.dup:
            a["queue.duplicate"] = True
        if m.replay:
            a["queue.replay"] = True
        return self.open(svc, f"process {m.queue}", CONSUMER, None, st, a, [Link(m.producer)])

    def ticket_update(self, svc, root, s, tk, state):
        """The worker tells ticket-status-service where the ticket is (what the app's status requests read). Returns the end."""
        if not tk.get("id"):
            return s
        c = self.open(svc, "PUT /v1/tickets/{id}", CLIENT, root, s, {"ticket.state": state, "server.address": "ticket-status-service"})
        srv = self.open("ticket-status-service", "ticket.update", SERVER, c, s + ms(1), {"ticket.state": state})
        return end(c, end(srv, self.db("ticket-status-service", srv, s + ms(2), "UPDATE", "tickets", 7) + ms(1)) + ms(1))


def conclude(tr, root, t, m, svc, outcome):
    """The attempt ends: for a technical failure the retry or dead-letter publish, then the ticket update and the root span. Returns the Out."""
    if outcome == "retry" and m.attempt >= MAX_ATTEMPTS:   # (a replay never fails technically, see the callers)
        outcome = "dead_lettered"
    out = NS(outcome=outcome, pub=None, pub_end=None, root=root.get_span_context(), settle=None, legs=[], later=None, end=None)
    if outcome in ("retry", "dead_lettered"):
        out.pub_end, out.pub = tr.publish(svc, root, t, f"{m.queue}.{'retry' if outcome == 'retry' else 'dlq'}", {"queue.attempt": m.attempt})
        t = out.pub_end
    t = tr.ticket_update(svc, root, t, m.tk, STATE_AFTER[outcome])
    root.set_attribute("queue.outcome", outcome)
    out.end = end(root, t + dur(1.5))
    return out


def _step(tr, svc, name, parent, s, op, table, d, cap=None, attrs=None):
    """A SERVER handler whose work is one DB call of d ns; 2 ms longer than d. With a cap (the caller's deadline) a step that does not fit is cut off at the cap."""
    sp = tr.open(svc, name, SERVER, parent, s, attrs)
    if cap is not None and s + d + ms(2) > cap:
        if cap - ms(1) > s + ms(1):
            tr.span(svc, f"{op} {table}", CLIENT, sp, s + ms(1), cap - ms(1), {"db.system.name": "postgresql", "db.operation.name": op, "db.collection.name": table})
        return end(sp, cap)
    return end(sp, tr.db(svc, sp, s + ms(1), op, table, 0, d) + ms(1))


def funding(tr, parent, t, tk, amount, to_wallet, budget_ms=None):
    """Funding between the brokerage account and the card wallet, called synchronously (a request and a reply, not a queue). It takes the money
    from the first source (the wallet; the brokerage cash if `to_wallet`), then from the money-market fund, then by selling securities (a
    provisional credit now, settled T+1). With a budget (the issuer's wait in a card authorization) it gives up at the budget.
    Returns (end, reason): reason is None when the money moved, else "timeout" or "denied" (over the funding limit, or the wallet and the money-market
    fund do not cover a purchase)."""
    card, f, vf = tk["card"], beats.bo_slow(t, "funding"), beats.bo_slow(t, "venue")
    cap = None if budget_ms is None else t + ms(budget_ms)
    first = card["cash"] if to_wallet else card["wallet"]
    from_first = min(first, amount)
    from_mmf = min(card["mmf"], amount - from_first)
    from_sales = round(amount - from_first - from_mmf, 2)
    uncovered = 0.0
    sp = tr.open("funding-service", "funding.request", SERVER, parent, t, {
        "funding.direction": "brokerage_to_wallet" if to_wallet else "wallet_to_brokerage", "funding.amount_usd": round(amount, 2),
        "funding.from_cash_usd": round(from_first, 2), "funding.from_money_market_usd": round(from_mmf, 2), "funding.from_sales_usd": max(0.0, from_sales)})
    head = [("ledger-service", "check_limits", "SELECT", "funding_limits", dur(9 * f)), ("wallet-balance-service", "lock_wallet", "SELECT", "wallet_balances", dur(12 * f))]
    if from_first > 0:
        head.append(("ledger-service" if to_wallet else "wallet-balance-service", "reserve_cash" if to_wallet else "debit_wallet", "UPDATE",
                     "ledger_balances" if to_wallet else "wallet_balances", dur(18 * f)))
    if from_mmf > 0:
        head.append(("ledger-service", "redeem_money_market", "INSERT", "mmf_redemptions", dur(45 * f)))
    tail = [("ledger-service", "post_transfer", "INSERT", "ledger_entries", dur(26 * f)),
            ("wallet-balance-service", "credit_wallet" if to_wallet else "credit_brokerage", "UPDATE", "wallet_balances", dur(22 * f))]
    c = t + ms(2)

    def run_steps(c, steps):
        for svc, name, op, table, d in steps:
            if cap is not None and (cap - c < ms(4) or c + d + ms(2) > cap):
                if cap - c >= ms(4):
                    _step(tr, svc, name, sp, c, op, table, d, cap)
                return None
            c = _step(tr, svc, name, sp, c, op, table, d)
        return c
    c = run_steps(c, head[:1])
    if c is not None and (uncovered > .005 or BO.random() < .015):  # the sources do not cover it, or the account is over its funding limit
        sp.set_attribute("funding.denied", True)
        return end(sp, c + ms(1), "funding denied", "FundingDenied"), "denied"
    c = None if c is None else run_steps(c, head[1:])
    if c is not None and from_sales > 0:
        vd, dd = dur(200 * vf), dur(14 * f)
        shares = max(1, round(from_sales / 40))
        s = tr.open("funding-service", "sell_to_fund", INTERNAL, sp, c, {"order.side": "sell", "order.quantity": shares, "order.notional_usd": from_sales})
        cs = tr.open("funding-service", "venue.send_order", CLIENT, s, c + ms(3), {"server.address": "venue-gateway"})
        if cap is not None and c + vd + dd + ms(20) > cap:  # the execution report does not come back in time: the call is cut off, with no server span
            if cap - c < ms(6):
                end(cs, c + ms(3), "no execution report before the caller's deadline", "DeadlineExceeded")
                end(s, c + ms(4))
                cap = max(cap, c + ms(4))
            else:
                end(cs, cap - ms(1), "no execution report before the caller's deadline", "DeadlineExceeded")
                end(s, cap)
            c = None
        else:
            vs = tr.open("venue-gateway", "FIX NewOrderSingle", SERVER, cs, c + ms(7), {"fix.msg_type": "D", "fix.side": "2"})
            tr.span("venue-gateway", "fix.execution_report", INTERNAL, vs, c + ms(7) + vd, c + ms(10) + vd, {"fix.exec_type": "F"})
            end(cs, end(vs, c + ms(12) + vd) + ms(3))
            c = tr.db("funding-service", s, c + ms(17) + vd, "INSERT", "executions", 0, dd)
            c = end(s, c + ms(3))
            c = run_steps(c, [("ledger-service", "provisional_credit", "INSERT", "ledger_entries", dur(30 * f))])
    c = None if c is None else run_steps(c, tail)
    if c is None:
        sp.set_attribute("funding.timed_out", True)
        return end(sp, cap, "funding did not finish within the caller's budget", "FundingTimeout"), "timeout"
    return end(sp, c + ms(1)), None


def reject(tr, root, t, m, svc, reason):
    root.set_attributes({"order.status": "rejected", "order.reject_reason": reason})
    return conclude(tr, root, t, m, svc, "failed")


def _split(total, n):
    cuts = sorted(BO.sample(range(1, total), n - 1)) if n > 1 else []
    return [b - a for a, b in zip([0] + cuts, cuts + [total])]


def order_execution(m, st, wait, depth):
    """Order execution (a confirmed trade, or one leg of a rebalance): validate, buying power (a funded customer's shortfall is funded from the card
    account, synchronously), compliance, smart order routing, a FIX session with partial fills, allocation, settlement instruction. 25-60 spans."""
    tk, o, svc = m.tk, m.tk["order"], "order-router"
    session = "regular" if regular_hours(st) else "extended"
    tr = Tr("order_execution", {**ids(tk), "order.id": o["id"], "order.side": o["side"], "order.symbol": o["symbol"], "order.quantity": o["qty"],
                                "order.notional_usd": o["notional"], "order.leg": tk["kind"] == "leg", "order.session": session})
    root = tr.consume(m, svc, st, wait, depth)
    t = tr.ticket_update(svc, root, st + ms(2), tk, "processing")
    sp = tr.open(svc, "order.validate", INTERNAL, root, t, {"order.type": "market" if session == "regular" else "limit", "order.time_in_force": "day"})
    t = end(sp, tr.db(svc, sp, t + ms(2), "SELECT", "instruments", 8) + ms(2))
    card = tk["card"]
    buy = o["side"] == "buy"
    sp = tr.open("ledger-service", "check_buying_power" if buy else "check_position", SERVER, root, t)
    e = tr.db("ledger-service", sp, t + ms(1), "SELECT", "ledger_balances" if buy else "positions", 14)
    short = max(0.0, o["notional"] - card["cash"]) if buy and tk["kind"] != "leg" else 0.0   # a leg of a rebalance is paid for by the sells of the same plan
    sp.set_attributes({"balance.cash_usd": card["cash"], "balance.shortfall_usd": round(short, 2)})
    t = end(sp, e + ms(1))
    if short > 0:
        if not card["funded"]:
            return reject(tr, root, t, m, svc, "insufficient_buying_power")
        t, why = funding(tr, root, t + ms(1), tk, short, False)
        if why:
            return reject(tr, root, t, m, svc, "funding_" + why)
        root.set_attribute("order.funded_from_card_account", True)
    sp = tr.open("compliance-service", "compliance.screen", SERVER, root, t + ms(1), {})
    c = tr.db("compliance-service", sp, sp.start_time + ms(1), "SELECT", "restricted_list", 6)
    c = tr.db("compliance-service", sp, c + ms(1), "SELECT", "trade_history", 16)
    c = tr.span("compliance-service", "position_limit.check", INTERNAL, sp, c + ms(1), c + ms(1) + dur(4))
    blocked = BO.random() < .01
    sp.set_attribute("compliance.restricted", blocked)
    t = end(sp, c + ms(1))
    if blocked:
        return reject(tr, root, t, m, svc, "restricted_security")
    venue = "ARCX" if session == "extended" else BO.choices([v for v, _ in VENUES], [w for _, w in VENUES])[0]
    t = tr.span(svc, "route_order", INTERNAL, root, t + ms(1), t + ms(1) + dur(6), {"routing.venue": venue, "routing.strategy": "best_price"}) + ms(1)
    vf = beats.bo_slow(st, "venue")
    cs = tr.open(svc, "venue.send_order", CLIENT, root, t, {"server.address": "venue-gateway", "routing.venue": venue})
    if not m.replay and BO.random() < beats.bo_fail(st, "venue_timeout", .02):
        t = end(cs, t + ms(VENUE_TIMEOUT_MS), f"no execution report within {VENUE_TIMEOUT_MS} ms", "VenueTimeoutError")
        return conclude(tr, root, t + ms(2), m, svc, "retry")
    vs = tr.open("venue-gateway", "FIX NewOrderSingle", SERVER, cs, t + ms(3), {"fix.msg_type": "D", "fix.side": "1" if buy else "2", "routing.venue": venue})
    nfill = min(o["qty"], BO.choices([1, 2, 3, 4, 5, 6], [.3, .28, .2, .1, .07, .05])[0])
    cancel = nfill >= 2 and BO.random() < .02
    c, fills = vs.start_time + dur(35 * vf), []
    for i, q in enumerate(_split(o["qty"], nfill)):
        cut = cancel and i == nfill - 1
        c += dur(60 * vf)
        tr.span("venue-gateway", "fix.execution_report", INTERNAL, vs, c, c + ms(2), {"fix.exec_type": "4" if cut else "F", "fix.last_qty": 0 if cut else q,
                                                                                    "fix.last_px": round(o["price"] * BO.uniform(.998, 1.002), 2)})
        if not cut:
            fills.append(q)
    t = end(cs, end(vs, c + ms(4)) + ms(2))
    for q in fills:
        sp = tr.open(svc, "record_execution", INTERNAL, root, t, {"execution.quantity": q})
        t = end(sp, tr.db(svc, sp, t + ms(1), "INSERT", "executions", 12) + ms(1))
    status = "partially_filled_cancelled" if cancel else "filled"
    sp = tr.open(svc, "allocate", INTERNAL, root, t, {"order.filled_quantity": sum(fills), "order.status": status})
    c = tr.serve("portfolio-service", "update_positions", sp, t + ms(1), "UPDATE", "holdings", 22)
    c = tr.serve("ledger-service", "post_trade", sp, c + ms(1), "INSERT", "ledger_entries", 30, {"ledger.entry_type": "trade"})
    t = end(sp, c + ms(1))
    root.set_attributes({"order.status": status, "order.filled_quantity": sum(fills), "order.venue": venue, "order.avg_price": round(o["price"], 2)})
    pe, ctx = tr.publish(svc, root, t + ms(1), "settlement.instructions", {"order.id": o["id"]})
    ce, _ = tr.publish("notification-service", root, pe + ms(1), "order.confirmed", {"order.id": o["id"]})
    out = conclude(tr, root, max(pe + ms(8), ce + ms(1)), m, svc, "completed")   # a rebalance leg has no ticket update to wait for, so a slow publish could outlast the root
    out.settle = NS(ctx=ctx, end=pe, order=o, notional=round(sum(fills) * o["price"], 2))
    return out


def rebalance_execute(m, st, wait, depth):
    """The consumer of an applied rebalance: loads the proposal, plans the legs, and puts one order per leg on the orders queue (each leg is an order_execution trace)."""
    tk, svc = m.tk, "order-router"
    tr = Tr("rebalance_execution", {**ids(tk), "rebalance.legs": len(tk["legs"])})
    root = tr.consume(m, svc, st, wait, depth)
    t = tr.ticket_update(svc, root, st + ms(2), tk, "processing")
    t = tr.serve("portfolio-service", "load_rebalance_proposal", root, t + ms(1), "SELECT", "rebalance_proposals", 25, {"rebalance.proposal": "latest"})
    t = tr.span(svc, "plan_legs", INTERNAL, root, t + ms(1), t + ms(1) + dur(8 + 2 * len(tk["legs"])), {"rebalance.legs": len(tk["legs"])})
    legs = []
    for leg in tk["legs"]:
        t, ctx = tr.publish(svc, root, t + ms(1), "orders", {"order.id": leg["order"]["id"], "order.symbol": leg["order"]["symbol"], "order.parent_ticket_id": tk["id"]})
        legs.append((leg, t, ctx))
    out = conclude(tr, root, t + ms(2), m, svc, "completed")
    out.legs = legs
    return out


def cash_transfer(m, st, wait, depth):
    """The consumer of a submitted transfer: limits and risk, then either an instant move to or from the card account, or an ACH entry to the bank
    (NACHA entry, batch, bank submit, status polls). A bank return (R01, R02, R03) can follow hours later as a trace of its own."""
    tk, x, svc, ach = m.tk, m.tk["transfer"], "transfers-service", "ach-gateway"
    tr = Tr("cash_transfer", {**ids(tk), "transfer.id": x["id"], "transfer.direction": x["direction"], "transfer.amount_usd": x["amount"], "transfer.counterparty": x["counterparty"]})
    root = tr.consume(m, svc, st, wait, depth)
    t = tr.ticket_update(svc, root, st + ms(2), tk, "processing")
    sp = tr.open(svc, "transfer.validate", INTERNAL, root, t, {})
    t = end(sp, tr.db(svc, sp, t + ms(1), "SELECT", "accounts", 8) + ms(1))
    t = tr.serve(svc, "limits.check", root, t + ms(1), "SELECT", "daily_limits", 11, {"limit.daily_usd": 25000})
    sp = tr.open("compliance-service", "aml.screen", SERVER, root, t + ms(1), {})
    c = sp.start_time + ms(1)
    c = tr.span("compliance-service", "sanctions.screen", CLIENT, sp, c, c + dur(70), {"server.address": "screening-vendor"})
    c = tr.db("compliance-service", sp, c + ms(1), "SELECT", "velocity_counters", 9)
    t = end(sp, c + ms(2))
    fs = tr.open("fraud-service", "score_transfer", SERVER, root, t + ms(1), {"transfer.amount_usd": x["amount"]})
    c = tr.db("fraud-service", fs, fs.start_time + ms(1), "SELECT", "customer_features", 8)
    mm = tr.open("model-serving", "infer_risk_model", SERVER, fs, c + ms(2), {"model.name": "transfer-risk-gbm", "model.version": "v12"})
    c = end(fs, end(mm, mm.start_time + dur(45)) + ms(2))
    t = tr.serve(svc, "idempotency.check", root, c + ms(1), "SELECT", "processed_transfers", 5, {"idempotency.key": x["id"]})
    if x["counterparty"] == "card_account":
        t = tr.serve("ledger-service", "post_transfer", root, t + ms(1), "INSERT", "ledger_entries", 28, {"ledger.entry_type": "transfer_card_account"})
        t = tr.serve("wallet-balance-service", "debit_wallet" if x["direction"] == "in" else "credit_wallet", root, t + ms(1), "UPDATE", "wallet_balances", 20)
    else:
        vs = tr.open(ach, "external_account.verify", CLIENT, root, t + ms(1), {"server.address": "account-verification-vendor"})
        t = end(vs, vs.start_time + dur(180))
        t = tr.db(ach, root, t + ms(1), "SELECT", "external_accounts", 7)
        sp = tr.open(ach, "nacha.build_entry", INTERNAL, root, t + ms(1), {"ach.sec_code": "WEB", "ach.entry_type": "debit" if x["direction"] == "in" else "credit"})
        t = end(sp, tr.db(ach, sp, sp.start_time + ms(1), "INSERT", "ach_entries", 10) + ms(1))
        t = tr.span(ach, "ach_batch.append", INTERNAL, root, t + ms(1), t + ms(1) + dur(12), {"ach.batch_id": f"B{hx(6)}"})
        bs = beats.bo_slow(st, "bank")
        if not m.replay and BO.random() < beats.bo_fail(st, "bank_down", .005):
            t = tr.span(ach, "bank.submit", CLIENT, root, t + ms(1), t + ms(1) + ms(4000), {"server.address": "partner-bank", "http.response.status_code": 503},
                        "partner bank unavailable (HTTP 503)", "503")
            return conclude(tr, root, t + ms(2), m, svc, "retry")
        sp = tr.open(ach, "bank.submit", CLIENT, root, t + ms(1), {"server.address": "partner-bank", "http.response.status_code": 202})
        t = end(sp, sp.start_time + dur(320 * bs))
        for i in range(BO.choice([1, 2, 2, 3])):
            s = t + dur(900)
            t = tr.span(ach, "bank.status_poll", CLIENT, root, s, s + dur(120 * bs), {"server.address": "partner-bank", "ach.status": "pending" if i == 0 else "accepted"})
        t = tr.serve("ledger-service", "post_transfer", root, t + ms(1), "INSERT", "ledger_entries", 28, {"ledger.entry_type": "ach_pending" if x["direction"] == "in" else "ach_debit"})
    pe, _ = tr.publish("notification-service", root, t + ms(1), "transfer.completed", {"transfer.id": x["id"]})
    out = conclude(tr, root, pe + ms(8), m, svc, "completed")
    if x["counterparty"] == "bank" and BO.random() < beats.bo_fail(st, "ach_return", .015):
        out.later = NS(delay=ms(BO.uniform(2, 6) * 3600 * 1000), code=BO.choice(["R01", "R02", "R03"]))
    return out


def ach_return(m, st, wait, depth):
    """The bank sent the entry back hours later (R01 insufficient funds, R02 closed account, R03 no account): reverse the ledger entry and tell the customer."""
    tk, x = m.tk, m.tk["transfer"]
    tr = Tr("ach_return", {**ids(tk), "transfer.id": x["id"], "ach.return_code": m.code})
    root = tr.consume(m, "ach-gateway", st, wait, depth)
    t = tr.db("ach-gateway", root, st + ms(2), "SELECT", "ach_entries", 9)
    t = tr.serve("ledger-service", "reverse_transfer", root, t + ms(1), "INSERT", "ledger_entries", 30, {"ledger.entry_type": "ach_return"})
    pe, _ = tr.publish("notification-service", root, t + ms(1), "transfer.returned", {"transfer.id": x["id"]})
    root.set_attribute("queue.outcome", "completed")
    return NS(outcome="completed", end=end(root, pe + ms(4)), pub=None, root=root.get_span_context(), settle=None, legs=[], later=None)


def cash_sweep(m, st, wait, depth):
    """A sweep event (a payroll deposit, a card purchase): read both balances, check the program limits with the card network, compare with the
    customer's target and floor, and move money either way."""
    tk, svc = m.tk, "sweep-service"
    card = tk["card"]
    cash, wallet = card["cash"] + tk.get("delta", 0.0), card["wallet"]
    tr = Tr("cash_sweep", {**ids(tk), "sweep.target_usd": card["target"], "sweep.floor_usd": card["floor"]})
    root = tr.consume(m, svc, st, wait, depth)
    t = tr.serve("wallet-balance-service", "get_balance", root, st + ms(2), "SELECT", "wallet_balances", 11, {"wallet.balance_usd": wallet})
    t = tr.serve("ledger-service", "get_cash_balance", root, t + ms(1), "SELECT", "ledger_balances", 13, {"balance.cash_usd": round(cash, 2)})
    cs = tr.open(svc, "program_limits.check", CLIENT, root, t + ms(1), {"server.address": "card-network"})
    vs = tr.open("card-network", "program_limits.check", SERVER, cs, cs.start_time + ms(3), {"program.name": "broker_card"})
    t = end(cs, end(vs, vs.start_time + dur(350 * beats.bo_slow(st, "network"), .35)) + ms(3))
    if not m.replay and BO.random() < beats.bo_fail(st, "ledger_lock", .01):
        t = tr.span("ledger-service", "lock.wait", INTERNAL, root, t + ms(1), t + ms(1) + ms(900), {"db.lock.wait_ms": 900}, "ledger row lock not granted within 900 ms", "LockTimeout")
        return conclude(tr, root, t + ms(2), m, svc, "retry")
    if card["funded"] and cash > card["target"] * 1.5:
        move, direction = round(cash - card["target"], 2), "to_card"
    elif card["funded"] and wallet < card["floor"]:
        move, direction = round(card["floor"] * 2 - wallet, 2), "to_wallet_topup"
    else:
        move, direction = 0.0, "none"
    t = tr.span(svc, "evaluate_rules", INTERNAL, root, t + ms(1), t + ms(1) + dur(3), {"sweep.decision": direction, "sweep.amount_usd": move})
    if move:
        t = tr.serve("ledger-service", "post_transfer", root, t + ms(1), "INSERT", "ledger_entries", 28, {"ledger.entry_type": "sweep"})
        t = tr.serve("wallet-balance-service", "credit_wallet", root, t + ms(1), "UPDATE", "wallet_balances", 20, {"wallet.credit_usd": move})
        t, _ = tr.publish("notification-service", root, t + ms(1), "sweep.completed", {"sweep.amount_usd": move})
    root.set_attributes({"sweep.decision": direction, "sweep.amount_usd": move})
    return conclude(tr, root, t + ms(2), m, svc, "completed")


def duplicate_delivery(m, st, wait, depth):
    """The broker delivered a message twice: the worker finds its idempotency key among the processed messages and drops it."""
    tr = Tr("duplicate_delivery", ids(m.tk))
    svc = "order-router" if m.queue == "orders" else "transfers-service" if m.queue == "transfers.outbound" else "sweep-service"
    root = tr.consume(m, svc, st, wait, depth)
    t = tr.db(svc, root, st + ms(1), "SELECT", "processed_messages", 6, **{"idempotency.found": True})
    root.set_attribute("queue.outcome", "duplicate")
    return NS(outcome="duplicate", end=end(root, t + ms(1)), pub=None, root=root.get_span_context(), settle=None, legs=[], later=None)


def balance_event(tk, t0):
    """A ledger entry that changes a customer's cash (payroll, dividend): a short trace of its own that puts a sweep event on the sweeps queue."""
    amt = round(BO.lognormvariate(math.log(1800), .7), 2)
    kind = BO.choice(["payroll_deposit", "payroll_deposit", "dividend", "transfer_in"])
    tr = Tr("balance_event", {**ids(tk), "ledger.entry_type": kind, "ledger.amount_usd": amt})
    root = tr.open("ledger-service", "POST /v1/ledger/entries", SERVER, None, t0, {"http.request.method": "POST", "http.route": "/v1/ledger/entries"})
    t = tr.db("ledger-service", root, t0 + ms(2), "INSERT", "ledger_entries", 18)
    pe, ctx = tr.publish("ledger-service", root, t + ms(1), "sweeps", {"account.id": tk["account"]})
    return NS(end=end(root, pe + ms(1)), ctx=ctx, pub_end=pe, delta=amt)


def card_purchase(tk, t0):
    """A card purchase by a customer whose wallet cannot cover it: the authorization asks funding to move money from the brokerage account,
    synchronously, inside the issuer's budget. Slow funding (a slow venue when securities have to be sold) means a decline 51 and a lost sale."""
    card = tk["card"]
    short = round(max(3.0, BO.lognormvariate(math.log(180), .9)), 2)
    amount = round(card["wallet"] + short, 2)
    tr = Tr("card_purchase", {**ids(tk), "card.id": card["card_id"], "wallet.id": card["wallet_id"], "payment.amount": amount, "payment.currency": "USD",
                              "wallet.jit_funding": True, "platform.program": "broker_card"})
    root = tr.open("pos-terminal", "card_present purchase", CLIENT, None, t0, {"terminal.target_ms": 2000})
    acq = tr.open("acquirer-gateway", "authorize", SERVER, root, t0 + dur(25, .3), {})
    auth = tr.open("authorization-service", "decide_authorization", SERVER, acq, acq.start_time + dur(40), {})
    c = tr.serve("card-controls-service", "evaluate_spend_controls", auth, auth.start_time + ms(2), "SELECT", "spend_controls", 14, {"controls.result": "pass"})
    sp = tr.open("wallet-balance-service", "reserve_funds", SERVER, auth, c + ms(1), {"wallet.available_usd": card["wallet"], "wallet.reserve_usd": amount,
                                                                                      "wallet.jit_funding": True, "wallet.shortfall_usd": short})
    c = end(sp, tr.db("wallet-balance-service", sp, sp.start_time + ms(1), "SELECT", "wallet_balances", 14) + ms(2))
    fs = tr.open("authorization-service", "funding.call", CLIENT, auth, c + ms(1), {"server.address": "funding-service"})
    e, why = funding(tr, fs, fs.start_time + ms(2), tk, short + 5, True, 3000)
    ok = why is None
    c = end(fs, e + ms(2), *(() if ok else (f"funding {why}", "Funding" + why.capitalize())))
    decision, code, reason = ("approved", "00", None) if ok else ("declined", "51", "funding_" + why)
    sweep = None
    if ok:
        c = tr.serve("ledger-service", "post_authorization_hold", auth, c + ms(1), "INSERT", "ledger_entries", 40, {"ledger.entry_type": "hold"})
        c, sweep = tr.publish("authorization-service", auth, c + ms(1), "sweeps", {"account.id": tk["account"]})
    auth.set_attributes({"authorization.decision": decision, "authorization.response_code": code, **({"authorization.decline_reason": reason} if reason else {})})
    ae = end(auth, c + ms(2))
    end(acq, ae + dur(15))
    root.set_attributes({"authorization.response_code": code, "authorization.decision": decision, "authorization.lost_sale": not ok,
                         **({"authorization.decline_reason": reason} if reason else {})})
    return NS(end=end(root, acq.end_time + dur(25)), ctx=sweep, pub_end=c if ok else None, delta=0.0)


def _lanes(tr, parent, t, n, lanes, svc, name, body):
    """n chunk spans on `lanes` parallel workers: each starts when its worker is free; body(span, start, i) builds the children and returns their end."""
    free = [t] * lanes
    for i in range(n):
        lane = min(range(lanes), key=free.__getitem__)
        s = free[lane] + dur(6)
        sp = tr.open(svc, name, INTERNAL, parent, s, {"chunk.index": i, "chunk.of": n})
        free[lane] = end(sp, body(sp, s, i) + ms(3))
    return max(free)


def pricing_run(st, day):
    """The nightly pricing and valuation: load the closing prices, price every position in chunks, write the account values, refresh the history."""
    n = BO.randint(24, 40)
    tr = Tr("pricing_valuation", {"pricing.trade_date": day})
    root = tr.open("market-data-service", "pricing.nightly", INTERNAL, None, st, {"pricing.chunks": n, "pricing.accounts": BO.randint(9000, 14000)})
    cs = tr.open("market-data-service", "quotes.load_closing_prices", CLIENT, root, st + ms(5), {"server.address": "quotes-vendor"})
    t = tr.db("market-data-service", root, end(cs, cs.start_time + dur(9000, .3)) + ms(3), "INSERT", "closing_prices", 4000)

    def chunk(sp, s, i):
        c = tr.db("portfolio-service", sp, s + ms(2), "SELECT", "holdings", 6000)
        c = tr.span("market-data-service", "price_positions", INTERNAL, sp, c + ms(1), c + ms(1) + dur(9000), {"pricing.positions": BO.randint(2000, 3500)})
        return tr.db("portfolio-service", sp, c + ms(1), "INSERT", "account_values", 4000)
    t = _lanes(tr, root, t + ms(4), n, 4, "market-data-service", "pricing.chunk", chunk)
    t = tr.db("portfolio-service", root, t + ms(3), "UPDATE", "price_history", 14000)
    return NS(end=end(root, t + ms(4)), outcome="completed")


def sweep_run(st, day):
    """The nightly sweep over every funded account, in chunks."""
    n = BO.randint(20, 36)
    tr = Tr("cash_sweep", {"sweep.run_date": day})
    root = tr.open("sweep-service", "sweep.nightly_run", INTERNAL, None, st, {"sweep.chunks": n, "sweep.accounts": BO.randint(2500, 4200)})
    t = tr.db("sweep-service", root, st + ms(3), "SELECT", "sweep_rules", 120)

    def chunk(sp, s, i):
        c = tr.serve("wallet-balance-service", "get_balances", sp, s + ms(1), "SELECT", "wallet_balances", 3000)
        c = tr.span("sweep-service", "evaluate_rules", INTERNAL, sp, c + ms(1), c + ms(1) + dur(2000), {"sweep.moves": BO.randint(20, 160)})
        return tr.serve("ledger-service", "post_transfers", sp, c + ms(1), "INSERT", "ledger_entries", 8000)
    t = _lanes(tr, root, t + ms(3), n, 4, "sweep-service", "sweep.chunk", chunk)
    return NS(end=end(root, t + ms(4)), outcome="completed")


def settlement_run(st, day, pending):
    """The end-of-day settlement run, a batch consumer of the day's settlement instructions (a link to each of the first 20): net per security, submit
    the file to the clearing agency (settles T+1), book cash and securities in chunks, settle the provisional credits of sell-to-fund, handle fails. 100+ spans."""
    n = BO.randint(22, 48)
    total = len(pending) + BO.randint(900, 1600)  # the firm's other customers' trades
    tr = Tr("settlement", {"settlement.trade_date": day, "settlement.batch_id": f"STL-{hx(6)}"})
    root = start(tracer("settlement-service", bo=True), "process settlement.instructions", CONSUMER, None, st,
                 {**tr.base, **MSG, "messaging.destination.name": "settlement.instructions", "messaging.operation.type": "process", "messaging.consumer.group.name": "settlement-service-workers",
                  "messaging.batch.message_count": total, "settlement.chunks": n, "settlement.instructions_from_orders": len(pending)},
                 [Link(p.ctx) for p in pending[:20]])
    t = tr.db("settlement-service", root, st + ms(4), "SELECT", "settlement_instructions", 6000)
    for sym in (sorted({p.order["symbol"] for p in pending}) + [f"SEC{BO.randint(100, 999)}" for _ in range(BO.randint(6, 12))])[:14]:
        t = tr.span("settlement-service", "net_position", INTERNAL, root, t + ms(1), t + ms(1) + dur(30), {"settlement.symbol": sym})
    cs = tr.open("settlement-service", "clearing.submit_file", CLIENT, root, t + ms(3), {"server.address": "clearing-gateway"})
    sv = tr.open("clearing-gateway", "submit_file", SERVER, cs, cs.start_time + ms(8), {"clearing.file_records": total})
    t = end(cs, end(sv, sv.start_time + dur(25000, .3)) + ms(4))
    p_fail, fails = beats.bo_fail(st, "settle_fail", .01), [0]

    def chunk(sp, s, i):
        c = tr.db("settlement-service", sp, s + ms(2), "UPDATE", "custody_positions", 9000)
        c = tr.serve("ledger-service", "post_settlement", sp, c + ms(1), "INSERT", "ledger_entries", 7000, {"ledger.entry_type": "settlement"})
        if BO.random() < p_fail:
            fails[0] += 1
            c = tr.span("settlement-service", "delivery.failed", INTERNAL, sp, c + ms(1), c + ms(1) + dur(40), {"settlement.fail_reason": "counterparty_short"},
                        "failed delivery: counterparty short", "SettlementFail")
            c = tr.span("settlement-service", "buy_in", INTERNAL, sp, c + ms(1), c + ms(1) + dur(8000), {"settlement.buy_in": True})
        return c
    t = _lanes(tr, root, t + ms(3), n, 6, "settlement-service", "settle.chunk", chunk)
    t = tr.serve("ledger-service", "settle_provisional_credits", root, t + ms(2), "UPDATE", "ledger_entries", 9000, {"settlement.clawed_back": fails[0]})
    t = tr.span("settlement-service", "report.generate", INTERNAL, root, t + ms(2), t + ms(2) + dur(12000))
    root.set_attributes({"settlement.failed_deliveries": fails[0], "queue.outcome": "completed"})
    return NS(end=end(root, t + ms(4)), outcome="completed")


def ticket_poll(tk, t0, app_tracer, state_at):
    """One status request of the app for a ticket: the app's client span, the API, ticket-status-service, the ticket store, the queue's lag and the
    worker heartbeat (and the ledger record when the work is done). state_at(t) -> (state, info) is what the ticket's processing says at t, the
    moment the status service reads the ticket store. Returns (end, state)."""
    wifi = tk["conv"]["conn"] == "wifi"
    net = lambda: ms(BO.uniform(15, 70) if wifi else BO.uniform(40, 180))
    base = {"bo.process": "ticket_status", "ticket.id": tk["id"], "account.id": tk["account"]}
    root = start(app_tracer, "GET", CLIENT, None, t0, {**base, "app.screen.name": "MainActivity", "http.request.method": "GET",
                                                       "url.full": f"{tk['conv']['base_url']}/v1/tickets/{tk['id']}"}, [Link(tk["producer"])])
    api_tr = tracer("concierge-api", bo=True)
    api = start(api_tr, "GET /v1/tickets/{id}", SERVER, root, t0 + net(), {**base, "http.request.method": "GET", "http.route": "/v1/tickets/{id}"})
    t = api.start_time
    for nm, lo, hi in (("auth.verify_token", 3, 12), ("session.load", 5, 20)):
        d = ms(BO.uniform(lo, hi))
        end(start(api_tr, nm, INTERNAL, api, t, {**base, "app.customer.id": tk["cust"]["id"]}), t + d)
        t += d
    tr = Tr("ticket_status", base)
    cs = tr.open("concierge-api", "GET", CLIENT, api, t + ms(1), {"http.request.method": "GET", "server.address": "ticket-status-service"})
    t_read = cs.start_time + ms(2)
    state, info = state_at(t_read)
    srv = tr.open("ticket-status-service", "ticket.status", SERVER, cs, t_read, {"ticket.state": state, "queue.attempt": info["attempt"]})
    c = tr.db("ticket-status-service", srv, t_read + ms(1), "SELECT", "tickets", 6, **{"ticket.state": state})
    if state in ("queued", "retrying", "processing"):
        lag = tr.open("ticket-status-service", "GET /v1/consumer-groups/{group}/lag", CLIENT, srv, c + ms(1), {"server.address": "ops-queue"})
        ls = tr.open("ops-queue", "consumer_group.lag", SERVER, lag, c + ms(3), {"messaging.destination.name": tk["queue"], **info.get("queue", {})})
        c = end(lag, end(ls, ls.start_time + dur(9)) + ms(2))
        c = tr.db("ticket-status-service", srv, c + ms(1), "SELECT", "worker_heartbeats", 4)
    if state == "completed":
        lc = tr.open("ticket-status-service", "GET /v1/ledger/records", CLIENT, srv, c + ms(1), {"server.address": "ledger-service"})
        c = end(lc, tr.serve("ledger-service", "ledger.lookup", lc, c + ms(3), "SELECT", "ledger_entries", 8) + ms(1))
    srv.set_attributes(info.get("queue", {}))
    sc = end(cs, end(srv, c + ms(1)) + ms(1))
    ae = end(api, sc + ms(BO.uniform(1, 3)))
    root.set_attributes({"ticket.state": state, "queue.attempt": info["attempt"], "http.response.status_code": 200, **info.get("queue", {})})
    return end(root, ae + net()), state


STATE_AFTER = {"completed": "completed", "failed": "failed", "retry": "retrying", "dead_lettered": "dead_lettered"}


def ticket_state(attempts, t):
    """What a ticket's processing says at time t. attempts: (start, end, outcome) of its processing traces; outcome is completed, failed, retry
    or dead_lettered. Before the first attempt it is queued; during one, processing; after one, what the attempt ended with (a dead-lettered ticket
    stays so until an operator's replay starts)."""
    state = "queued"
    for s, e, o in sorted(attempts):
        if t < s:
            return state
        if t < e:
            return "processing"
        state = STATE_AFTER[o]
    return state
