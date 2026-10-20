"""Backfill ~4 hours of synthetic card-authorization traces (8h ago -> 4h ago).

Normal traffic answers the card network well under the 4,000 ms issuer budget.
Spikes hit Mastercard traffic only: the internal issuer-gateway node gw-mc-02
loses MIP sessions on link mc-mip-link-b, so responses wait for a free session.
  - 3 moderate spikes: issuer response ~4-5 s
  - 1 major spike: issuer response ~30 s
Programs with stand-in (STIP) get a network approval at 4 s. The
jit_funded_prepaid program has no stand-in: its cards wait for the late
issuer response, and past 30 s the acquirer times out and declines (91).
"""
import math, os, random, time
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.trace import SpanKind, set_span_in_context, Status, StatusCode

for line in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip("\"'"))

ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "https://api.honeycomb.io").rstrip("/") + "/v1/traces"
HEADERS = {"x-honeycomb-team": os.environ["HONEYCOMB_API_KEY"]}

providers = {}
def tracer(svc):
    if svc not in providers:
        p = TracerProvider(resource=Resource.create({"service.name": svc, "service.version": "2026.10.3",
                                                     "deployment.environment.name": "production"}))
        p.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=ENDPOINT, headers=HEADERS),
                                                max_queue_size=300_000, max_export_batch_size=512,
                                                schedule_delay_millis=200))
        providers[svc] = p
    return providers[svc].get_tracer(svc)

rng = random.Random(42)
def ln(median, sigma): return median * math.exp(rng.gauss(0, sigma))

MIN = 60 * 10**9
NOW = time.time_ns()
START = NOW - 8 * 60 * MIN
END = START + 4 * 60 * MIN
ISSUER_BUDGET_MS = 4000
ACQUIRER_TIMEOUT_MS = 30000

# (offset minutes from START, duration minutes, peak wait ms, label)
SPIKES = [(50, 12, 4400, "moderate"), (115, 8, 4700, "moderate"),
          (160, 5, 31000, "major"), (205, 10, 4300, "moderate")]

MERCHANTS = [  # name, mcc, category, median amount, city, state
    ("Corner Coffee", "5814", "fast_food", 7, "Philadelphia", "PA"),
    ("FreshMart Grocery", "5411", "grocery", 62, "Denver", "CO"),
    ("QuickFuel #212", "5541", "fuel", 48, "Dallas", "TX"),
    ("City Parking", "7523", "parking", 14, "Chicago", "IL"),
    ("Hardware Hub", "5251", "hardware", 85, "Columbus", "OH"),
    ("BookNook", "5942", "bookstores", 28, "Portland", "OR"),
    ("Urban Pharmacy", "5912", "pharmacy", 31, "Atlanta", "GA"),
    ("Bistro 9", "5812", "restaurants", 54, "Austin", "TX"),
    ("RideNow", "4121", "rideshare", 23, "Seattle", "WA"),
    ("CloudSoft", "5734", "software", 49, "San Jose", "CA"),
]
# account id, program, weight, stand-in enabled
PLATFORMS = [("acct_fleetline", "fleet_fuel_cards", .25, True), ("acct_gigwallet", "gig_worker_payouts", .25, True),
             ("acct_spendly", "expense_management", .30, True), ("acct_campuspay", "jit_funded_prepaid", .20, False)]
NETWORKS = [("visa", 0.50, ["gw-visa-01", "gw-visa-02"]), ("mastercard", 0.40, ["gw-mc-01", "gw-mc-02"]),
            ("discover", 0.10, ["gw-disc-01"])]
LINKS = {"gw-mc-01": "mc-mip-link-a", "gw-mc-02": "mc-mip-link-b", "gw-visa-01": "visa-eas-link-a",
         "gw-visa-02": "visa-eas-link-b", "gw-disc-01": "disc-link-a"}
BINS = {"visa": "445512", "mastercard": "531094", "discover": "601127"}

def spike_at(t_ns):
    for off, dur, peak, label in SPIKES:
        s = START + off * MIN
        e = s + dur * MIN
        if s <= t_ns < e:
            x = (t_ns - s) / (e - s)
            return peak, label, math.sin(math.pi * x)  # ramp up, then down
    return None

def pick(options, w=1):
    r, acc = rng.random(), 0
    for o in options:
        acc += o[w]
        if r < acc: return o
    return options[-1]

def emit(t0):
    ms = lambda m: t0 + int(m * 1_000_000)
    def sp(svc, name, start, parent=None, kind=SpanKind.INTERNAL, attrs=None):
        ctx = set_span_in_context(parent) if parent is not None else None
        return tracer(svc).start_span(name, context=ctx, kind=kind, start_time=ms(start), attributes=attrs or {})

    m = rng.choice(MERCHANTS)
    plat, program, _, stip = pick(PLATFORMS, 2)
    net_name, _, nodes = pick(NETWORKS)
    node = rng.choice(nodes)
    entry = pick([("contactless", .60), ("chip", .25), ("ecommerce", .12), ("swipe", .03)])[0]
    amount = round(max(1.0, ln(m[3], 0.6)), 2)
    product = "prepaid" if program == "jit_funded_prepaid" else pick([("debit", .65), ("credit", .35)])[0]
    biz = {"payment.amount": amount, "payment.currency": "USD", "payment.entry_mode": entry,
           "payment.channel": "ecommerce" if entry == "ecommerce" else "card_present",
           "merchant.name": m[0], "merchant.mcc": m[1], "merchant.category": m[2],
           "merchant.city": m[4], "merchant.state": m[5],
           "card.network": net_name, "card.product": product, "card.bin": BINS[net_name],
           "card.id": f"card_{rng.getrandbits(32):08x}", "wallet.id": f"wal_{rng.getrandbits(24):06x}",
           "platform.account_id": plat, "platform.program": program, "program.stand_in_enabled": stip}

    root_svc = "checkout-web" if entry == "ecommerce" else "pos-terminal"
    root = sp(root_svc, "ecommerce checkout" if entry == "ecommerce" else "card_present purchase", 0,
              kind=SpanKind.CLIENT, attrs=dict(biz, **{"terminal.target_ms": 2000}))
    acq_s = ln(25, .3)
    acq = sp("acquirer-gateway", "authorize", acq_s, root, SpanKind.SERVER,
             {"acquirer.name": "demo-acquirer", "card.network": net_name, "payment.amount": amount,
              "acquirer.timeout_ms": ACQUIRER_TIMEOUT_MS})
    net_s = acq_s + ln(25, .3)
    net = sp("card-network", "route_authorization", net_s, acq, SpanKind.SERVER,
             {"network.name": net_name, "iso8583.mti": "0100", "network.issuer_timeout_ms": ISSUER_BUDGET_MS,
              "program.stand_in_enabled": stip})
    gw_s = net_s + ln(35, .35)
    gw = sp("issuer-gateway", "ISO8583 0100 authorization", gw_s, net, SpanKind.SERVER,
            dict(biz, **{"iso8583.mti": "0100", "gateway.node": node, "network.link.id": LINKS[node],
                         "issuer.budget_ms": ISSUER_BUDGET_MS}))
    c = gw_s
    d = sp("issuer-gateway", "decode_iso8583", c, gw); c += ln(2, .3); d.end(ms(c))
    tv = sp("token-vault", "detokenize_pan", c, gw, SpanKind.SERVER,
            {"token.type": "network_token" if entry in ("contactless", "ecommerce") else "pan"})
    c += ln(22, .35); tv.end(ms(c))

    c += ln(3, .3)
    auth = sp("authorization-service", "decide_authorization", c, gw, SpanKind.SERVER,
              {"payment.amount": amount, "card.network": net_name, "merchant.mcc": m[1],
               "platform.account_id": plat, "platform.program": program})
    c += 1
    decision, code, reason = "approved", "00", None

    s = sp("card-controls-service", "evaluate_spend_controls", c, auth, SpanKind.SERVER); c += ln(25, .35)
    if rng.random() < 0.015:
        decision, code, reason = "declined", "57", rng.choice(["mcc_blocked", "velocity_limit"])
    s.set_attributes({"controls.result": reason or "pass", "merchant.mcc": m[1]}); s.end(ms(c))

    if decision == "approved":
        f = sp("fraud-service", "score_authorization", c, auth, SpanKind.SERVER)
        mm = sp("model-serving", "infer_risk_model", c + ln(5, .3), f, SpanKind.SERVER,
                {"model.name": "auth-risk-gbm", "model.version": "v41"})
        dur = ln(70, .4)
        if rng.random() < 0.005:  # natural tail: GC pause
            dur *= rng.uniform(6, 12); mm.set_attribute("runtime.gc_pause", True)
        mm.end(ms(c + 5 + dur)); c += 5 + dur + ln(20, .3)
        score = round(min(0.99, rng.betavariate(1.2, 18)), 3)
        if score > 0.3 and rng.random() < 0.5:
            decision, code, reason = "declined", "59", "suspected_fraud"
        f.set_attributes({"fraud.score": score, "fraud.decision": "decline" if reason == "suspected_fraud" else "allow"})
        f.end(ms(c))

    if decision == "approved":
        w = sp("wallet-balance-service", "reserve_funds", c, auth, SpanKind.SERVER,
               {"wallet.jit_funding": program == "jit_funded_prepaid"})
        q = sp("wallet-balance-service", "SELECT wallet_balances FOR UPDATE", c + 3, w, SpanKind.CLIENT,
               {"db.system.name": "postgresql", "db.operation.name": "SELECT"})
        qd = ln(18, .5); q.end(ms(c + 3 + qd)); c += 3 + qd + ln(8, .3)
        avail = round(ln(400, 1.0), 2)
        if avail < amount or rng.random() < 0.02:
            decision, code, reason = "declined", "51", "insufficient_funds"
        w.set_attributes({"wallet.available_usd": avail, "wallet.reserve_usd": amount,
                          "wallet.sufficient": reason != "insufficient_funds"})
        w.end(ms(c))

    if decision == "approved":
        l = sp("ledger-service", "post_authorization_hold", c, auth, SpanKind.SERVER, {"ledger.entry_type": "hold"})
        i = sp("ledger-service", "INSERT ledger_entries", c + 4, l, SpanKind.CLIENT,
               {"db.system.name": "postgresql", "db.operation.name": "INSERT"})
        idur = ln(55, .4); i.end(ms(c + 4 + idur)); c += 4 + idur + ln(6, .3); l.end(ms(c))

    h = sp("webhook-dispatcher", "enqueue issuing.authorization.created", c, auth, SpanKind.PRODUCER,
           {"messaging.system": "kafka", "messaging.destination.name": "platform-webhooks",
            "platform.account_id": plat})
    c += ln(22, .4); h.end(ms(c))
    c += ln(4, .3)
    auth.set_attributes({"authorization.decision": decision, "authorization.response_code": code,
                         **({"authorization.decline_reason": reason} if reason else {})})
    auth.end(ms(c))

    # Response path: acquire a MIP session on this node's link, then send 0110
    wait, link_state, in_use, queue = ln(1.5, .5), "healthy", rng.randint(4, 18), rng.randint(0, 3)
    spike = spike_at(t0) if node == "gw-mc-02" else None
    sess = sp("issuer-gateway", "mip.session.acquire", c, gw)
    if spike:
        peak, label, f = spike
        link_state, in_use, queue = "degraded", 32, int(40 + 400 * f)
        if rng.random() < 0.3 + 0.7 * f:
            wait = peak * (0.75 + 0.25 * f) * rng.uniform(0.95, 1.05)
            sess.add_event("mip.session.reset", {"reset.reason": "keepalive_timeout",
                                                 "network.link.id": LINKS[node]}, timestamp=ms(c + 1))
        else:
            wait = ln(150, .5)
    c += wait
    sess.set_attributes({"gateway.session_pool.max": 32, "gateway.session_pool.in_use": in_use,
                         "gateway.session_pool.wait_ms": round(wait, 1), "gateway.queue_depth": queue,
                         "network.link.id": LINKS[node], "network.link.state": link_state})
    sess.end(ms(c))
    snd = sp("issuer-gateway", "send_iso8583_0110", c, gw, SpanKind.CLIENT, {"iso8583.mti": "0110"})
    c += ln(4, .3); snd.end(ms(c))

    issuer_ms = c - gw_s
    late = issuer_ms > ISSUER_BUDGET_MS
    acq_deadline = acq_s + ACQUIRER_TIMEOUT_MS
    timed_out = False
    if late and stip:
        source, code_out, final = "stand_in_processing", "00", "approved"
        net.add_event("issuer.timeout", {"issuer.timeout_ms": ISSUER_BUDGET_MS}, timestamp=ms(gw_s + ISSUER_BUDGET_MS))
        net_e = gw_s + ISSUER_BUDGET_MS + ln(45, .3)
        net.add_event("stand_in.decision", {"stip.response_code": "00"}, timestamp=ms(net_e - 5))
        gw.set_status(Status(StatusCode.ERROR, "Issuer response after network timeout; stand-in decided"))
        gw.add_event("response.discarded_by_network", {"late_by_ms": round(issuer_ms - ISSUER_BUDGET_MS)}, timestamp=ms(c))
    elif late and c + ln(30, .3) > acq_deadline:
        # No stand-in and the issuer is slower than the acquirer will wait
        timed_out = True
        source, code_out, final = "acquirer_timeout", "91", "declined"
        net_e = acq_deadline
        net.add_event("issuer.timeout", {"issuer.timeout_ms": ISSUER_BUDGET_MS, "stand_in.available": False},
                      timestamp=ms(gw_s + ISSUER_BUDGET_MS))
        net.set_status(Status(StatusCode.ERROR, "Request cancelled by acquirer timeout"))
        gw.set_status(Status(StatusCode.ERROR, "Issuer response after acquirer timeout; transaction declined"))
        gw.add_event("response.discarded_by_network", {"late_by_ms": round(issuer_ms - ISSUER_BUDGET_MS)}, timestamp=ms(c))
    else:
        source, code_out, final = "issuer", code, decision
        net_e = c + ln(30, .3)
        if late:
            net.add_event("issuer.timeout", {"issuer.timeout_ms": ISSUER_BUDGET_MS, "stand_in.available": False},
                          timestamp=ms(gw_s + ISSUER_BUDGET_MS))
            gw.set_status(Status(StatusCode.ERROR, "Issuer response exceeded 4,000 ms budget"))
    gw.set_attributes({"network.link.state": link_state, "issuer.response_ms": round(issuer_ms, 1),
                       "issuer.overrun_ms": round(max(0, issuer_ms - ISSUER_BUDGET_MS), 1),
                       "issuer.response_late": late, "network.stand_in": late and stip,
                       "authorization.decision": decision, "authorization.response_code": code})
    gw.end(ms(c))
    net.set_attributes({"network.stand_in": late and stip, "network.response_source": source,
                        "network.response_code": code_out})
    net.end(ms(net_e))
    if timed_out:
        acq_e = acq_deadline
        acq.set_status(Status(StatusCode.ERROR, "No response from network within 30,000 ms"))
        acq.add_event("acquirer.timeout", {"acquirer.timeout_ms": ACQUIRER_TIMEOUT_MS}, timestamp=ms(acq_e))
    else:
        acq_e = net_e + ln(20, .3)
    acq.set_attributes({"authorization.response_code": code_out, "acquirer.timed_out": timed_out})
    acq.end(ms(acq_e))
    root_e = acq_e + ln(25, .3)
    root.set_attributes({"authorization.response_code": code_out, "authorization.response_source": source,
                         "authorization.decision": final, "terminal.wait_ms": round(root_e, 1),
                         "issuer.response_late": late, "acquirer.timed_out": timed_out,
                         **({"authorization.decline_reason": reason} if reason and source == "issuer" else {}),
                         **({"authorization.decline_reason": "issuer_unavailable"} if timed_out else {})})
    if timed_out:
        root.set_status(Status(StatusCode.ERROR, "Authorization timed out at terminal"))
    root.end(ms(root_e))
    return late, issuer_ms, timed_out, root_e

t, n, late_n, to_n, worst, worst_root = START, 0, 0, 0, 0, 0
while t < END:
    late, im, to, re = emit(t)
    n += 1; late_n += late; to_n += to; worst = max(worst, im); worst_root = max(worst_root, re)
    hours = (t - START) / (60 * MIN)
    rate = 0.5 * (0.85 + 0.3 * math.sin(2 * math.pi * hours / 4))  # traces per second
    t += int(rng.expovariate(rate) * 1e9)

for p in providers.values(): p.shutdown()
print(f"traces={n} late={late_n} acquirer_timeouts={to_n} worst_issuer_ms={worst:.0f} worst_root_ms={worst_root:.0f}")
