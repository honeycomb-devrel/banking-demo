"""Back office (issue #35): the queues, workers and nightly runs behind the three confirm tools, and the status requests of the app.

The Concierge only puts a message on a queue and hands the customer a ticket (turn.py, `conv["tickets"]`). Everything here happens after the
conversations are built, in traces of their own that only link back (processes.py has one builder per process):

  * Each queue has workers; a worker owns some partitions (a customer's account always lands on the same one, so one account's operations run in
    order) and takes one message at a time. Arrivals are the real enqueue times, the service time is the length of the trace just built, so a burst
    (market open, payday) builds a backlog and drains, and `queue.wait_ms` is what the backlog made it. A stuck worker takes nothing until its beat ends.
  * A failed attempt is put back with a back-off (a trace per attempt, each linked to the publish span before it). The third failure goes to the
    dead-letter queue; an operator replays most of them later. Brokers sometimes deliver a message twice; the second delivery is dropped early.
  * Around the conversations: payroll and dividend entries and funded card purchases (they put sweep events on the `sweeps` queue), the nightly
    pricing, sweep and settlement runs, and ACH returns hours after a transfer.
  * After a confirm answer the app asks for the status of the ticket until the work is done (or the customer leaves); each request is a trace.

All randomness comes from BO (runtime.py), never from R: the conversations are the same with or without this module. A trace is kept only if all of
its spans fit the window; work that would end after it is not shown (the next day's run does not know about it).
"""
import datetime as dt, hashlib, heapq, math
from collections import defaultdict
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

from common.timeutil import MIN, fmt_utc
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from . import beats, processes as P
from .conversation import add_status_turn
from .customers import account_id, card_account, holdings, price_of
from .runtime import BO, SINK, SPANS, BoIds, _res, ms, with_marker

ET = ZoneInfo("America/New_York")
# queue -> consumer service, workers, pick-up latency of an idle consumer (ms), back-off before attempt 2 and 3 (s)
# (the pick-up latency is the poll interval of the consumer group: an idle worker finds a new message after this long)
QUEUES = {"orders": dict(svc="order-router", workers=4, lag=(800, 5000), backoff=(5, 30)),
          "transfers.outbound": dict(svc="transfers-service", workers=2, lag=(2000, 12000), backoff=(60, 600)),
          "sweeps": dict(svc="sweep-service", workers=1, lag=(300, 2500), backoff=(10, 60)),
          "ach.returns": dict(svc="ach-gateway", workers=1, lag=(100, 500), backoff=(30, 120))}
PARTITIONS = 12
CLASS_SYMBOLS = {"Stocks": ["FXA-EQ", "NVD-EQ", "ACM-EQ", "ORB-EQ", "SPY-IX"], "Bonds": ["BNDX", "TLT-BD", "AGG-BD"], "Real Estate": ["VNQ-RE"], "Cash": ["MMF-MM"]}
BALANCE_EVENTS_PER_DAY, CARD_PURCHASES_PER_DAY = 100, 80   # at 250 conversations on an average weekday
REPLAY_SHARE, DUPLICATE_SHARE = .85, .005
FINAL = ("completed", "failed", "dead_lettered")
GAPS = [2, 4, 8, 15, 30, 30, 30, 30, 30, 30, 30, 30]       # seconds between the status requests of the app, before jitter
MORNING = [0, 0, 0, 0, 0, 1, 4, 8, 8, 5, 3, 2, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0]  # US Eastern hour of day: payroll lands early

LAST = None   # the report of the latest run


def hx(n): return f"{BO.getrandbits(n * 4):0{n}x}".upper()


class Msg:
    """A message on a queue. enq: end of the producer span it links to (ns), None when the link is only a cause (an ACH return); ready: when a worker may
    take it (enq plus the back-off of a retry)."""
    def __init__(self, queue, tk, producer, enq, ready=None, attempt=1, dup=False, replay=False, code=None):
        self.queue, self.tk, self.producer, self.enq, self.attempt, self.dup, self.replay, self.code = queue, tk, producer, enq, attempt, dup, replay, code
        self.ready = enq if ready is None else ready
        self.start = self.end = self.order = self.worker = None


class Ev:
    """A job without a queue: a nightly run or an ambient event, at `ready`."""
    def __init__(self, kind, ready, **kw):
        self.kind, self.ready = kind, ready
        self.__dict__.update(kw)


def poisson(lam):
    if lam > 20:
        return max(0, round(BO.gauss(lam, math.sqrt(lam))))
    n, p, limit = 0, 1.0, math.exp(-lam)
    while True:
        p *= BO.random()
        if p <= limit:
            return n
        n += 1


class Sim:
    def __init__(self, lo, hi, per_day):
        self.lo, self.hi, self.scale = lo, hi, per_day / 250
        self.heap, self.n = [], 0
        self.free, self.log = {}, defaultdict(list)    # (queue, worker) -> free at; -> the messages the worker took, in order
        self.tickets = {}                              # ticket id -> NS(tk, msgs, attempts)
        self.settle = []                               # the settlement instructions published so far
        self.svc_ms = defaultdict(lambda: 2000.0)      # queue -> running mean of the service time (ms)
        self.stats = defaultdict(lambda: defaultdict(list))   # process -> {"spans": [...]}; "wait:<queue>" -> [ms]
        self.samples = defaultdict(list)               # process -> [(span count, trace id)] of the traces kept
        self.counts = defaultdict(int)

    def push(self, x):
        heapq.heappush(self.heap, (x.ready, self.n, x))
        self.n += 1

    def put(self, m):
        """Put a first-attempt message on its queue (and, now and then, deliver it twice)."""
        self.push(m)
        if BO.random() < DUPLICATE_SHARE and not m.replay:
            self.push(Msg(m.queue, m.tk, m.producer, m.enq, m.enq + ms(BO.uniform(50, 800)), dup=True))

    def keep(self, process, build):
        """Run `build()` with its spans held; keep them if all fit the window. Returns (result, kept)."""
        SINK.held = []
        try:
            out = build()
            held = SINK.held
        finally:
            SINK.held = None
        if held and all(self.lo <= s.start_time and s.end_time <= self.hi for s in held):
            SPANS.export(held)
            self.stats[process]["spans"].append(len(held))
            self.samples[process].append((len(held), next(s for s in held if s.parent is None).get_span_context().trace_id))
            return out, True
        self.counts["dropped (past the window)"] += 1
        return out, False

    def run(self):
        while self.heap:
            _, _, x = heapq.heappop(self.heap)
            if isinstance(x, Ev):
                self.event(x)
            else:
                self.consume(x)

    # ----- queues
    def depth(self, w, enq):
        n = 0
        for x in reversed(self.log[w]):
            if x.start <= enq:
                break
            if x.ready <= enq:
                n += 1
        return n

    def consume(self, m):
        q = QUEUES[m.queue]
        m.worker = (m.queue, int(m.tk["partition"]) % q["workers"])
        free = self.free.get(m.worker, 0)
        s = m.ready + ms(BO.uniform(*q["lag"])) if m.ready >= free else free + ms(BO.uniform(2, 10))
        until = beats.stuck_until(s, m.queue)
        if until:   # a stuck worker takes nothing until the beat ends; then the backlog drains one message after another
            s = max(s, until + ms(BO.uniform(100, 1000)), free + ms(2))
        m.start, m.order = s, self.n
        self.n += 1
        depth = self.depth(m.worker, m.enq if m.enq is not None else m.ready)
        self.log[m.worker].append(m)
        wait = None if m.enq is None else s - m.enq
        if s >= self.hi:
            self.free[m.worker] = s
            return
        build = self.builder(m)
        out, ok = self.keep(build.__name__, lambda: build(m, s, wait, depth))
        self.free[m.worker] = max(s, out.end)
        m.end = out.end
        if not ok:
            return
        self.svc_ms[m.queue] = .9 * self.svc_ms[m.queue] + .1 * (out.end - s) / 1e6
        if wait is not None and m.attempt == 1 and not m.dup:   # (the wait of a retry is its back-off)
            self.stats["wait:" + m.queue]["ms"].append(wait / 1e6)
        self.counts[f"{m.queue}: {out.outcome}"] += 1
        tid = m.tk.get("id")
        if tid and not m.dup and m.queue != "ach.returns":
            self.tickets[tid].attempts.append((s, out.end, out.outcome))
        if out.outcome == "retry":
            self.push(Msg(m.queue, m.tk, out.pub, out.pub_end, out.pub_end + ms(BO.uniform(*q["backoff"]) * 1000 * m.attempt), m.attempt + 1))
        elif out.outcome == "dead_lettered" and BO.random() < REPLAY_SHARE:   # an operator replays it
            self.push(Msg(m.queue, m.tk, out.pub, out.pub_end, out.pub_end + ms(BO.uniform(20, 120) * 60_000), m.attempt + 1, replay=True))
        if out.settle:
            self.settle.append(out.settle)
        for leg, pe, ctx in out.legs:
            self.put(Msg("orders", leg, ctx, pe))
        if out.later:
            self.push(Msg("ach.returns", {**m.tk, "id": None, "parent": m.tk["id"]}, out.root, None, out.end + out.later.delay, code=out.later.code))

    def builder(self, m):
        if m.dup:
            return P.duplicate_delivery
        if m.queue == "orders":
            return P.rebalance_execute if m.tk["kind"] == "rebalance" else P.order_execution
        return {"transfers.outbound": P.cash_transfer, "sweeps": P.cash_sweep, "ach.returns": P.ach_return}[m.queue]

    # ----- jobs without a queue
    def event(self, e):
        t = e.ready
        if e.kind == "pricing":
            self.keep("pricing_run", lambda: P.pricing_run(t, e.day))
        elif e.kind == "sweep_run":
            self.keep("sweep_run", lambda: P.sweep_run(t, e.day))
        elif e.kind == "settlement":
            pending = [p for p in self.settle if p.end < t]
            self.settle = [p for p in self.settle if p.end >= t]
            self.keep("settlement_run", lambda: P.settlement_run(t, e.day, pending))
        elif e.kind in ("balance", "purchase"):
            tk = e.tk
            out, ok = self.keep("balance_event" if e.kind == "balance" else "card_purchase",
                                lambda: (P.balance_event if e.kind == "balance" else P.card_purchase)(tk, t))
            if ok and out.ctx is not None:
                self.put(Msg("sweeps", {**tk, "delta": out.delta}, out.ctx, out.pub_end))
            if e.kind == "purchase":
                self.counts["card purchases funded" if ok and out.ctx is not None else "card purchases declined (51)" if ok else "card purchases dropped"] += 1


# ----- what the run needs to know about a customer

_portfolio = {}


def portfolio_value(c, day):
    if (c["id"], day) not in _portfolio:
        _portfolio[c["id"], day] = sum(h["quantity"] * h["price"] for h in holdings(c, day))
    return _portfolio[c["id"], day]


def tk_for(c, day, t, kind, **kw):
    card = card_account(c, day)
    acct = account_id(c)
    return {"cust": c, "account": acct, "card": card, "day": day, "kind": kind, "partition": int(hashlib.md5(acct.encode()).hexdigest(), 16) % PARTITIONS,
            **kw}


def from_conversations(sim, convs):
    """The tickets the Concierge handed out: one queue message each."""
    for conv in convs:
        c = conv["cust"]
        for t in conv["tickets"]:
            day = fmt_utc(t["enq"])[:10]
            if t["kind"] == "trade":
                price = price_of(t["symbol"])
                tk = tk_for(c, day, t["enq"], "trade", order={"id": "ORD-" + hx(7), "side": t["side"], "symbol": t["symbol"], "qty": t["qty"],
                                                              "price": price, "notional": round(t["qty"] * price, 2)})
                queue = "orders"
            elif t["kind"] == "transfer":
                card_acct = card_account(c, day)["funded"] and BO.random() < .5
                tk = tk_for(c, day, t["enq"], "transfer", transfer={"id": "TRF-" + hx(7), "direction": t["direction"], "amount": t["amount"],
                                                                    "counterparty": "card_account" if card_acct else "bank"})
                queue = "transfers.outbound"
            else:
                tk = tk_for(c, day, t["enq"], "rebalance", legs=[])
                card = tk["card"]
                for k, share in t["moves"].items():
                    sym = BO.choice(CLASS_SYMBOLS[k])
                    price = price_of(sym)
                    qty = max(1, round(abs(share) / 100 * portfolio_value(c, day) / price))
                    tk["legs"].append(tk_for(c, day, t["enq"], "leg", parent=t["id"], order={
                        "id": "ORD-" + hx(7), "side": "buy" if share > 0 else "sell", "symbol": sym, "qty": qty, "price": price, "notional": round(qty * price, 2)}))
                queue = "orders"
            tk.update(id=t["id"], queue=queue, producer=t["producer"], enq=t["enq"], answer_at=t["answer_at"], conv=conv)
            sim.tickets[t["id"]] = NS(tk=tk, msgs=[], attempts=[])
            sim.put(Msg(queue, tk, t["producer"], t["enq"]))
    sim.counts["tickets (confirm answers)"] = len(sim.tickets)


def ambient(sim, customers):
    """Payroll and dividend entries and funded card purchases through the window, and the nightly runs."""
    from .traffic import hour_weights, usable_end
    hw, slot = hour_weights(), 10 * MIN
    lo, hi = sim.lo, usable_end(sim.hi)
    t = lo
    funded_by_day = {}
    while t + slot <= hi:
        local = dt.datetime.fromtimestamp(t / 1e9, ET)
        level = {5: .55, 6: .5}.get(local.weekday(), 1.0)
        day = fmt_utc(t)[:10]
        if day not in funded_by_day:   # not setdefault: its default would be computed again for every slot
            funded_by_day[day] = [c for c in customers if card_account(c, day)["funded"]]
        funded = funded_by_day[day]
        mid = t + slot // 2
        lam_b = sim.scale * level * BALANCE_EVENTS_PER_DAY * (MORNING[local.hour] + .2) / (sum(MORNING) + 4.8) / 6 * beats.ambient(mid, "sweeps")
        lam_p = sim.scale * level * CARD_PURCHASES_PER_DAY * hw[local.hour] / 6
        for _ in range(poisson(lam_b)):
            c = BO.choice(customers)
            at = t + BO.randrange(slot)
            sim.push(Ev("balance", at, tk=tk_for(c, day, at, "sweep")))
        stuck = beats.stuck_until(mid, "sweeps") is not None   # wallets are not topped up: more purchases need funding, and there is no money-market fund left to take it from
        for _ in range(poisson(lam_p * (2.5 if stuck else 1)) if funded else 0):
            c = BO.choice(funded)
            at = t + BO.randrange(slot)
            tk = tk_for(c, day, at, "purchase")
            if stuck:
                tk["card"] = {**tk["card"], "mmf": 0.0}
            sim.push(Ev("purchase", at, tk=tk))
        t += slot
    d = dt.datetime.fromtimestamp(lo / 1e9, ET).date() - dt.timedelta(days=1)
    end_day = dt.datetime.fromtimestamp(sim.hi / 1e9, ET).date() + dt.timedelta(days=1)
    while d <= end_day:
        for kind, hour in (("pricing", 2), ("sweep_run", 3), ("settlement", 20)):
            at = int(dt.datetime(d.year, d.month, d.day, hour, tzinfo=ET).timestamp() * 1e9) + ms(BO.uniform(-10, 10) * 60_000)
            if lo <= at < sim.hi:
                sim.push(Ev(kind, at, day=(d - dt.timedelta(days=1) if kind == "pricing" else d).isoformat()))
        d += dt.timedelta(days=1)


# ----- the status requests of the app

def poll_tracer(conv):
    """The conversation's Android client, for traces whose ids come from BO (the conversation's own tracer draws them from R)."""
    if "bo_tracer" not in conv:
        prov = with_marker(TracerProvider(resource=_res(conv["res"]), id_generator=BoIds(), shutdown_on_exit=False))
        prov.add_span_processor(SimpleSpanProcessor(SINK))
        conv["bo_tracer"] = prov.get_tracer("concierge-android")
    return conv["bo_tracer"]


def state_at_fn(sim, rec):
    """What the status service reads about a ticket at time t, from the processing traces that were built: the state, and for a waiting ticket the
    place in the queue (the messages ahead of it on its worker) and a guess of the time to go. The app's status requests and the agent's check_ticket
    tool both read it."""
    rec.msgs = [m for w in sim.log.values() for m in w if m.tk is rec.tk]
    msgs = [m for m in rec.msgs if not m.dup and m.start is not None]

    def at(t):
        attempts = sorted(rec.attempts)
        state = P.ticket_state(attempts, t)
        started = sum(1 for s, _, _ in attempts if s <= t)
        info = {"attempt": max(1, started if state in ("processing", "completed", "failed", "dead_lettered") else started + 1)}
        if state in ("queued", "retrying"):
            cur = next((m for m in msgs if m.enq <= t < m.start), None)
            if cur is not None and t < cur.ready:      # backing off before the next attempt: not in the queue yet, so no place in it
                info["queue"] = {"queue.eta_s": round((cur.ready - t) / 1e9 + sim.svc_ms[cur.queue] / 1000, 1)}
            elif cur is not None:                      # in the queue: the messages ahead of it on its worker that have not started
                ahead = sum(1 for x in sim.log[cur.worker] if x.order < cur.order and t < x.start)
                info["queue"] = {"queue.position": ahead, "queue.eta_s": round((ahead + 1) * sim.svc_ms[cur.queue] / 1000, 1)}
        return state, info
    return at


ASK_AFTER_CONFIRM, ASK_WHEN_WAITING = .5, .85   # chance that a customer asks the Concierge about the ticket they were just given (more when it is still not done)


def status_turns(sim, convs):
    """A customer who was just given a ticket sometimes asks the Concierge where it stands (issue #43): one more turn at the end of that conversation, made by
    the check_ticket tool, which reads the state the back office had at that moment. Built after the queues have been worked, so the answer is true."""
    from .traffic import usable_end
    by_cust = defaultdict(list)
    for conv in convs:
        by_cust[conv["cust"]["id"]].append(conv)
    n = 0
    for conv in convs:
        if not conv["tickets"]:
            continue
        rec = sim.tickets.get(conv["tickets"][-1]["id"])
        mine = sorted(by_cust[conv["cust"]["id"]], key=lambda x: x["turns"][0][0])
        later = [x["turns"][0][0] for x in mine if x["turns"][0][0] > conv["turns"][0][0]]
        t_max = min([usable_end(sim.hi)] + [t - 5_000_000_000 for t in later])      # the turn ends before the customer's next conversation (5 s to spare)
        at = state_at_fn(sim, rec)
        look = conv["turns"][-1][1] + ms(30_000)
        p = ASK_WHEN_WAITING if at(look)[0] not in FINAL else ASK_AFTER_CONFIRM
        if BO.random() < p and add_status_turn(conv, at, t_max):
            n += 1
    sim.counts["tickets the customer asked the Concierge about"] = n


def status_requests(sim):
    for rec in sim.tickets.values():
        tk = rec.tk
        conv = tk["conv"]
        at = state_at_fn(sim, rec)
        t = tk["answer_at"] + ms(BO.uniform(1000, 3000))
        for i in range(len(GAPS) + 2):
            (e, state), ok = sim.keep("ticket_poll", lambda: P.ticket_poll(tk, t, poll_tracer(conv), at))
            if not ok:
                sim.counts["status requests dropped (past the window)"] += 1
                break
            sim.counts["status requests"] += 1
            sim.stats["poll"]["states"].append(state)
            if state in FINAL:
                break
            waiting = state == "queued" and (at(e)[1].get("queue", {}).get("queue.position", 0) > 10)
            if BO.random() < (.15 if waiting else .04):    # the customer leaves the screen
                sim.counts["customers who stopped asking"] += 1
                break
            t = e + ms(GAPS[min(i, len(GAPS) - 1)] * 1000 * BO.uniform(.8, 1.2))


def run(customers, convs, start, endt, per_day):
    """Build every back-office trace for the conversations just built and the window around them. The spans go to SPANS."""
    global LAST
    _portfolio.clear()
    sim = Sim(start, endt, per_day)
    from_conversations(sim, convs)
    ambient(sim, customers)
    sim.run()
    status_turns(sim, convs)
    status_requests(sim)
    LAST = sim
    return sim


def print_trees(spans, sim=None, lines=40):
    """One sample span tree for each process: the trace with the median number of spans."""
    sim = sim or LAST
    by = defaultdict(list)
    for s in spans:
        by[s["tid"]].append(s)
    for process, found in sorted(sim.samples.items(), key=lambda kv: -max(n for n, _ in kv[1])):
        n, tid = sorted(found)[len(found) // 2]
        ss = sorted(by[tid], key=lambda s: s["start"])
        kids, t0, shown = defaultdict(list), ss[0]["start"], [0]
        for s in ss:
            kids[s["pid"]].append(s)
        print(f"\nsample trace: {NAMES.get(process, process)} ({n} spans, {(max(s['end'] for s in ss) - t0) / 1e6:,.0f} ms)")

        def walk(s, depth):
            shown[0] += 1
            if shown[0] <= lines:
                print(f"  {'  ' * depth}{s['svc']}: {s['name']}  [{s['kind'].lower()}] +{(s['start'] - t0) / 1e6:,.0f} ms, {(s['end'] - s['start']) / 1e6:,.0f} ms{'  ERROR' if s['err'] else ''}")
            for k in kids[s["sid"]]:
                walk(k, depth + 1)
        for r in kids[None]:
            walk(r, 0)
        if shown[0] > lines:
            print(f"  ... {shown[0] - lines} more spans")


NAMES = {"order_execution": "order execution", "rebalance_execute": "rebalance execution", "cash_transfer": "cash transfer", "ach_return": "ACH return",
         "cash_sweep": "cash sweep", "duplicate_delivery": "duplicate delivery", "balance_event": "balance event", "card_purchase": "card purchase (funded)",
         "pricing_run": "nightly pricing", "sweep_run": "nightly sweep", "settlement_run": "settlement run", "ticket_poll": "ticket status request"}


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))]


def report(sim=None):
    sim = sim or LAST
    if sim is None:
        return
    print("\nback office (queues, workers, nightly runs, ticket status):")
    names = NAMES
    rows = [(k, v["spans"]) for k, v in sim.stats.items() if v["spans"]]
    for k, spans in sorted(rows, key=lambda r: -len(r[1])):
        print(f"  {names.get(k, k):<24} traces {len(spans):>5}  spans/trace min {min(spans):>3} p50 {pct(spans, 50):>3} max {max(spans):>3}  spans {sum(spans):>6}")
    for q in QUEUES:
        w = sim.stats["wait:" + q]["ms"]
        if w:
            print(f"  queue {q:<19} messages {len(w):>5}  wait ms p50 {pct(w, 50):>8,.0f}  p99 {pct(w, 99):>9,.0f}  max {max(w):>9,.0f}")
    print("  " + "; ".join(f"{k} {v}" for k, v in sorted(sim.counts.items())))
    states = sim.stats["poll"]["states"]
    if states:
        print("  ticket status answers:", {s: states.count(s) for s in sorted(set(states))})
    print(f"  back-office spans: {sum(sum(v['spans']) for v in sim.stats.values() if 'spans' in v and v['spans'])}")
