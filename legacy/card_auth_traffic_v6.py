"""Backfill ~4 hours of synthetic card-authorization traces (33h ago -> 29h ago).

Only root spans (pos-terminal / checkout-web) are exported. Each run gets a
unique run.id resource attribute.

The root span carries only business fields and outcome: symptom fields
(issuer.response_late, sla_breach, response_source) and infrastructure fields
(gateway.node, cloud.region, card.bin) live on the issuer-side spans only.

Normal traffic answers the card network well under the 4,000 ms issuer budget.
Spikes hit Mastercard traffic only: the internal issuer-gateway node gw-mc-02
loses MIP sessions on link mc-mip-link-b, so responses wait for a free session.
The gateway routes BIN range 5310-5319 (Summit Community Bank) to gw-mc-02.

Summit's portfolio is mostly acct_fleetline fleet fuel cards held by a few
large fleet customers who buy fuel in the southwest. So BubbleUp on the slow
traces shows who and where is affected: platform account, fleet customers,
fuel merchants, merchant.region=southwest -- as well as the root cause.
Business attributes ride on every span (as Baggage + BaggageSpanProcessor
would do), so any slow span carries them.
  - 3 moderate spikes: issuer response ~4-5 s
  - 1 major spike: issuer response ~30 s
Programs with stand-in (STIP) get a network approval at 4 s. The
jit_funded_prepaid program has no stand-in: its cards wait for the late
issuer response, and past 30 s the acquirer times out and declines (91).
"""
import math, os, random, time, uuid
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
VERSION = "2026.10.3"
RUN_ID = f"run-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{uuid.uuid4().hex[:6]}"
ROOT_SERVICES = {"pos-terminal", "checkout-web"}

providers = {}
def tracer(svc):
    if svc not in providers:
        p = TracerProvider(resource=Resource.create({"service.name": svc, "service.version": VERSION,
                                                     "deployment.environment.name": "production",
                                                     "run.id": RUN_ID}))
        if svc in ROOT_SERVICES:  # child spans are built for timing but not exported
            p.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=ENDPOINT, headers=HEADERS),
                                                max_queue_size=300_000, max_export_batch_size=512,
                                                schedule_delay_millis=200))
        providers[svc] = p
    return providers[svc].get_tracer(svc)

rng = random.Random(5150)
def ln(median, sigma): return median * math.exp(rng.gauss(0, sigma))

MIN = 60 * 10**9
NOW = time.time_ns()
START = NOW - 33 * 60 * MIN  # 33 hours ago
END = START + 4 * 60 * MIN
ISSUER_BUDGET_MS = 4000
ACQUIRER_TIMEOUT_MS = 30000

# (offset minutes from START, duration minutes, peak wait ms, label)
SPIKES = [(50, 12, 4400, "moderate"), (115, 8, 4700, "moderate"),
          (160, 5, 34000, "major"), (205, 10, 4300, "moderate")]

def pick(options, w=1):
    r, acc = rng.random(), 0
    for o in options:
        acc += o[w]
        if r < acc: return o
    return options[-1]

BRANDS = [  # name, mcc, category, median amount, risk tier
    ("Corner Coffee", "5814", "fast_food", 7, "low"),
    ("FreshMart Grocery", "5411", "grocery", 62, "low"),
    ("QuickFuel", "5541", "fuel", 48, "medium"),
    ("City Parking", "7523", "parking", 14, "low"),
    ("Hardware Hub", "5251", "hardware", 85, "low"),
    ("BookNook", "5942", "bookstores", 28, "low"),
    ("Urban Pharmacy", "5912", "pharmacy", 31, "medium"),
    ("Bistro 9", "5812", "restaurants", 54, "low"),
    ("RideNow", "4121", "rideshare", 23, "medium"),
    ("CloudSoft", "5734", "software", 49, "high"),
]
REGIONS = {"TX": "southwest", "AZ": "southwest", "NM": "southwest", "CO": "mountain", "IL": "midwest",
           "OH": "midwest", "OR": "west", "WA": "west", "CA": "west", "GA": "southeast", "FL": "southeast",
           "PA": "northeast", "MA": "northeast"}
CITIES = [  # city, state, postal code, lat, lon
    ("Philadelphia", "PA", "19103", 39.952, -75.165), ("Denver", "CO", "80202", 39.752, -104.999),
    ("Dallas", "TX", "75201", 32.787, -96.799), ("Chicago", "IL", "60601", 41.886, -87.622),
    ("Columbus", "OH", "43215", 39.962, -83.000), ("Portland", "OR", "97204", 45.518, -122.679),
    ("Atlanta", "GA", "30303", 33.753, -84.390), ("Austin", "TX", "78701", 30.270, -97.742),
    ("Seattle", "WA", "98101", 47.610, -122.334), ("San Jose", "CA", "95113", 37.336, -121.890),
    ("Boston", "MA", "02108", 42.358, -71.064), ("Miami", "FL", "33131", 25.765, -80.190),
]
FLEET_CITIES = [  # truck-stop fuel locations used by fleet drivers
    ("Houston", "TX", "77029", 29.762, -95.260), ("San Antonio", "TX", "78219", 29.450, -98.430),
    ("El Paso", "TX", "79927", 31.650, -106.290), ("Laredo", "TX", "78045", 27.590, -99.480),
]

def store(b, city, name=None, median=None):
    return {"merchant.id": f"mer_{rng.getrandbits(24):06x}", "merchant.name": name or b[0],
            "merchant.mcc": b[1], "merchant.category": b[2], "merchant.risk_tier": b[4],
            "merchant.city": city[0], "merchant.state": city[1], "merchant.postal_code": city[2],
            "merchant.region": REGIONS[city[1]], "merchant.country": "US",
            "merchant.geo.lat": round(city[3] + rng.uniform(-.03, .03), 4),
            "merchant.geo.lon": round(city[4] + rng.uniform(-.03, .03), 4),
            "_median": median or b[3]}

# Each brand has 4 store locations in different cities -> 40 merchant ids
STORES = [store(b, city) for b in BRANDS for city in rng.sample(CITIES, 4)]
# Truck-stop fuel stores in the southwest -> 6 merchant ids
FLEET_STORES = [store(BRANDS[2], c, name="QuickFuel Truck Plaza", median=180) for c in FLEET_CITIES]

# account id, program, weight, stand-in enabled, platform tier
PLATFORMS = [("acct_fleetline", "fleet_fuel_cards", .25, True, "enterprise"),
             ("acct_gigwallet", "gig_worker_payouts", .25, True, "growth"),
             ("acct_spendly", "expense_management", .30, True, "enterprise"),
             ("acct_campuspay", "jit_funded_prepaid", .20, False, "starter")]
FLEETLINE = PLATFORMS[0]
FLEET_JIT = ("acct_fleetline", "fleet_jit_fuel", 0, False, "enterprise")  # no stand-in

# Gateway routing by BIN range: one issuing bank per gateway node
# network, weight (of non-Summit traffic), bin range, sample bin, issuer bank, node, link, cloud region
BIN_ROUTES = [
    ("visa", .3125, "4455-4459", "445512", "Lakeside Trust", "gw-visa-01", "visa-eas-link-a", "us-east-1"),
    ("visa", .3125, "4532-4539", "453201", "Pioneer National Bank", "gw-visa-02", "visa-eas-link-b", "us-west-2"),
    ("mastercard", .25, "5455-5459", "545512", "Harbor Federal", "gw-mc-01", "mc-mip-link-a", "us-west-2"),
    ("discover", .125, "6011-6011", "601127", "Meridian Credit Union", "gw-disc-01", "disc-link-a", "us-east-1"),
]
SUMMIT = ("mastercard", 0, "5310-5319", "531094", "Summit Community Bank", "gw-mc-02", "mc-mip-link-b", "us-east-2")

# Large fleet customers on Summit-issued fleet cards: name, share of Summit fleet cards
FLEET_CUSTOMERS = [("Lone Star Logistics", .75), ("Mesa Freight Lines", .10), ("Gulf Coast Delivery", .08),
                   ("Red Rock Haulers", .07)]
FLEET_IDS = {n: f"cus_{rng.getrandbits(32):08x}" for n, _ in FLEET_CUSTOMERS}

def card(route, plat, cust_id, segment, tier, name=None, tenure=None):
    product = "prepaid" if plat[1] == "jit_funded_prepaid" else \
        "credit" if segment == "fleet" else pick([("debit", .65), ("credit", .35)])[0]
    c = {"customer.id": cust_id, "customer.segment": segment, "customer.tier": tier,
         "customer.tenure_days": tenure or int(min(2400, max(3, ln(320, 1.0)))),
         "card.id": f"card_{rng.getrandbits(32):08x}", "wallet.id": f"wal_{rng.getrandbits(24):06x}",
         "card.network": route[0], "card.bin_range": route[2],
         "card.issuer_bank": route[4], "card.product": product,
         "card.product_tier": "fleet" if segment == "fleet" else
             pick([("standard", .60), ("premium", .30), ("elite", .10)])[0],
         "card.form_factor": "physical" if segment == "fleet" else pick([("physical", .70), ("virtual", .30)])[0],
         "platform.account_id": plat[0], "platform.program": plat[1],
         "program.stand_in_enabled": plat[3], "platform.tier": plat[4], "_route": route}
    if name: c["customer.name"] = name
    return c

def consumer():
    return f"cus_{rng.getrandbits(32):08x}", pick([("consumer", .80), ("small_business", .20)])[0], \
        pick([("standard", .75), ("premium", .25)])[0]

CARDS = []
for _ in range(2000):  # other banks: random mix of programs, consumers and merchants
    cid, seg, tier = consumer()
    CARDS.append(card(pick(BIN_ROUTES), pick(PLATFORMS, 2), cid, seg, tier))
FLEET_TENURE = {n: int(rng.uniform(900, 2200)) for n in FLEET_IDS}
for _ in range(500):  # Summit Community Bank (~20% of traffic): mostly fleet cards
    if rng.random() < .90:
        name = pick(FLEET_CUSTOMERS)[0]
        plat = FLEET_JIT if name == "Lone Star Logistics" and rng.random() < .35 else FLEETLINE
        CARDS.append(card(SUMMIT, plat, FLEET_IDS[name], "fleet", "business", name, FLEET_TENURE[name]))
    else:
        cid, seg, tier = consumer()
        CARDS.append(card(SUMMIT, pick(PLATFORMS[1:], 2), cid, seg, tier))

INTERCHANGE = {"credit": 0.018, "debit": 0.008, "prepaid": 0.012}

def spike_at(t_ns):
    for off, dur, peak, label in SPIKES:
        s = START + off * MIN
        e = s + dur * MIN
        if s <= t_ns < e:
            x = (t_ns - s) / (e - s)
            return peak, label, math.sin(math.pi * x)  # ramp up, then down
    return None

def bucket(a):
    return "<$10" if a < 10 else "$10-50" if a < 50 else "$50-200" if a < 200 else ">$200"

def emit(t0):
    ms = lambda m: t0 + int(m * 1_000_000)
    def sp(svc, name, start, parent=None, kind=SpanKind.INTERNAL, attrs=None):
        ctx = set_span_in_context(parent) if parent is not None else None
        return tracer(svc).start_span(name, context=ctx, kind=kind, start_time=ms(start),
                                      attributes={**biz, **(attrs or {})})  # baggage on every span

    cust = rng.choice(CARDS)
    fleet = cust["customer.segment"] == "fleet"
    st = rng.choice(FLEET_STORES) if fleet and rng.random() < .92 else rng.choice(STORES)
    net_name, _, _, _, _, node, link, region = cust["_route"]
    stip, program, product = cust["program.stand_in_enabled"], cust["platform.program"], cust["card.product"]
    entry = "chip" if fleet else pick([("contactless", .60), ("chip", .25), ("ecommerce", .12), ("swipe", .03)])[0]
    wallet_type = pick([("apple_pay", .55), ("google_pay", .35), ("samsung_pay", .10)])[0] \
        if entry == "contactless" and rng.random() < .6 else "none"
    tx_type = "preauth" if st["merchant.category"] in ("fuel", "restaurants") and rng.random() < .5 \
        else pick([("purchase", .95), ("incremental", .03), ("account_verification", .02)])[0]
    amount = 0.0 if tx_type == "account_verification" else round(max(1.0, ln(st["_median"], 0.6)), 2)
    interchange = round(amount * INTERCHANGE[product], 4)
    biz = {k: v for k, v in st.items() if not k.startswith("_")}
    biz.update({k: v for k, v in cust.items() if not k.startswith("_")})
    biz.update({"payment.amount": amount, "payment.currency": "USD", "payment.entry_mode": entry,
                "payment.channel": "ecommerce" if entry == "ecommerce" else "card_present",
                "payment.amount_bucket": bucket(amount), "payment.is_cross_border": rng.random() < .02,
                "transaction.type": tx_type, "wallet.type": wallet_type,
                "revenue.interchange_usd": interchange})

    root_svc = "checkout-web" if entry == "ecommerce" else "pos-terminal"
    root = sp(root_svc, "ecommerce checkout" if entry == "ecommerce" else "card_present purchase", 0,
              kind=SpanKind.CLIENT, attrs=dict(biz, **{"terminal.target_ms": 2000}))
    acq_s = ln(25, .3)
    acq = sp("acquirer-gateway", "authorize", acq_s, root, SpanKind.SERVER,
             {"acquirer.name": "demo-acquirer", "card.network": net_name, "payment.amount": amount,
              "merchant.id": st["merchant.id"], "merchant.region": st["merchant.region"],
              "acquirer.timeout_ms": ACQUIRER_TIMEOUT_MS})
    net_s = acq_s + ln(25, .3)
    net = sp("card-network", "route_authorization", net_s, acq, SpanKind.SERVER,
             {"network.name": net_name, "iso8583.mti": "0100", "network.issuer_timeout_ms": ISSUER_BUDGET_MS,
              "program.stand_in_enabled": stip, "card.bin_range": cust["card.bin_range"]})
    gw_s = net_s + ln(35, .35)
    gw = sp("issuer-gateway", "ISO8583 0100 authorization", gw_s, net, SpanKind.SERVER,
            dict(biz, **{"iso8583.mti": "0100", "card.bin": cust["_route"][3], "gateway.node": node, "network.link.id": link,
                         "cloud.region": region, "issuer.budget_ms": ISSUER_BUDGET_MS}))
    c = gw_s
    d = sp("issuer-gateway", "decode_iso8583", c, gw); c += ln(2, .3); d.end(ms(c))
    rt = sp("issuer-gateway", "route_by_bin", c, gw,
            attrs={"card.bin_range": cust["card.bin_range"], "gateway.node": node, "cloud.region": region})
    c += ln(1, .3); rt.end(ms(c))
    tv = sp("token-vault", "detokenize_pan", c, gw, SpanKind.SERVER,
            {"token.type": "network_token" if entry in ("contactless", "ecommerce") else "pan"})
    c += ln(22, .35); tv.end(ms(c))

    c += ln(3, .3)
    auth = sp("authorization-service", "decide_authorization", c, gw, SpanKind.SERVER,
              {"payment.amount": amount, "card.network": net_name, "merchant.id": st["merchant.id"],
               "merchant.mcc": st["merchant.mcc"], "merchant.region": st["merchant.region"],
               "customer.id": cust["customer.id"], "customer.segment": cust["customer.segment"],
               "customer.tier": cust["customer.tier"], "transaction.type": tx_type,
               "platform.account_id": cust["platform.account_id"], "platform.program": program,
               **({"customer.name": cust["customer.name"]} if "customer.name" in cust else {})})
    c += 1
    decision, code, reason = "approved", "00", None

    s = sp("card-controls-service", "evaluate_spend_controls", c, auth, SpanKind.SERVER); c += ln(25, .35)
    if rng.random() < 0.015:
        decision, code, reason = "declined", "57", rng.choice(["mcc_blocked", "velocity_limit"])
    s.set_attributes({"controls.result": reason or "pass", "merchant.mcc": st["merchant.mcc"]}); s.end(ms(c))

    if decision == "approved":
        f = sp("fraud-service", "score_authorization", c, auth, SpanKind.SERVER,
               {"customer.id": cust["customer.id"], "customer.tenure_days": cust["customer.tenure_days"],
                "merchant.risk_tier": st["merchant.risk_tier"]})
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
               {"wallet.jit_funding": program == "jit_funded_prepaid", "customer.id": cust["customer.id"]})
        q = sp("wallet-balance-service", "SELECT wallet_balances FOR UPDATE", c + 3, w, SpanKind.CLIENT,
               {"db.system.name": "postgresql", "db.operation.name": "SELECT"})
        qd = ln(18, .5); q.end(ms(c + 3 + qd)); c += 3 + qd + ln(8, .3)
        avail = round(ln(4000 if fleet else 400, 1.0), 2)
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
            "platform.account_id": cust["platform.account_id"]})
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
                                                 "network.link.id": link}, timestamp=ms(c + 1))
        else:
            wait = ln(150, .5)
    c += wait
    sess.set_attributes({"gateway.session_pool.max": 32, "gateway.session_pool.in_use": in_use,
                         "gateway.session_pool.wait_ms": round(wait, 1), "gateway.queue_depth": queue,
                         "gateway.node": node, "network.link.id": link, "network.link.state": link_state,
                         "cloud.region": region})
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
    stand_in = late and stip
    cost = {"authorization.sla_breach": late, "stand_in.liability_usd": amount if stand_in else 0.0,
            "authorization.lost_sale": timed_out}
    gw.set_attributes({"network.link.state": link_state, "issuer.response_ms": round(issuer_ms, 1),
                       "issuer.overrun_ms": round(max(0, issuer_ms - ISSUER_BUDGET_MS), 1),
                       "issuer.response_late": late, "network.stand_in": stand_in,
                       "authorization.decision": decision, "authorization.response_code": code, **cost})
    gw.end(ms(c))
    net.set_attributes({"network.stand_in": stand_in, "network.response_source": source,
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
    root.set_attributes({"authorization.response_code": code_out,
                         "authorization.decision": final, "terminal.wait_ms": round(root_e, 1),
                         "acquirer.timed_out": timed_out, "authorization.lost_sale": timed_out,
                         "stand_in.liability_usd": cost["stand_in.liability_usd"],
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
print(f"run_id={RUN_ID} traces={n} late={late_n} acquirer_timeouts={to_n} worst_issuer_ms={worst:.0f} worst_root_ms={worst_root:.0f}")
