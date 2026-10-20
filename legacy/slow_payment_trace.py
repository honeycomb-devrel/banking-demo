"""Send one synthetic card-present authorization trace to Honeycomb.

Story: a shopper taps a card at a register. The issuer processor must answer the
network within 4,000 ms (Mastercard Processing stand-in threshold). The
wallet-balance-service waits on a row lock held by an ACH settlement batch, so
the issuer answers in 4,090 ms. The network has already stood in (STIP) at 4,000 ms.
The late answer is discarded, and the issuer is liable for the stand-in approval.
"""
import os, time
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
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
        p = TracerProvider(resource=Resource.create({"service.name": svc, "service.version": "2026.10.2",
                                                     "deployment.environment.name": "production"}))
        p.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=ENDPOINT, headers=HEADERS)))
        providers[svc] = p
    return providers[svc].get_tracer(svc)

T0 = time.time_ns() - 10_000_000_000
def ns(ms): return T0 + int(ms * 1_000_000)

def span(svc, name, start, parent=None, kind=SpanKind.INTERNAL, **attrs):
    ctx = set_span_in_context(parent) if parent is not None else None
    return tracer(svc).start_span(name, context=ctx, kind=kind, start_time=ns(start), attributes=attrs)

ISSUER_BUDGET_MS = 4000

# Merchant side
pos = span("pos-terminal", "card_present purchase", 0, kind=SpanKind.CLIENT,
           **{"payment.amount": 84.17, "payment.currency": "USD", "payment.entry_mode": "contactless_emv",
              "merchant.name": "Corner Coffee", "merchant.mcc": "5814", "terminal.id": "term_7731",
              "terminal.wait_ms": 4300})
acq = span("acquirer-gateway", "authorize", 30, pos, SpanKind.SERVER, **{"acquirer.name": "demo-acquirer"})
net = span("card-network", "route_authorization", 60, acq, SpanKind.SERVER,
           **{"network.name": "mastercard", "iso8583.mti": "0100",
              "network.issuer_timeout_ms": ISSUER_BUDGET_MS, "network.stand_in": True,
              "network.response_code": "00", "network.response_source": "stand_in_processing"})

# Issuer processor
edge = span("network-gateway", "ISO8583 0100 authorization", 120, net, SpanKind.SERVER,
            **{"iso8583.mti": "0100", "issuer.budget_ms": ISSUER_BUDGET_MS, "issuer.response_ms": 4090,
               "issuer.overrun_ms": 4090 - ISSUER_BUDGET_MS, "issuer.response_late": True,
               "issuer.response_discarded": True, "card.id": "card_3f9a21c7", "wallet.id": "wal_51c0e8"})
auth = span("authorization-service", "decide_authorization", 135, edge, SpanKind.SERVER,
            **{"authorization.id": "auth_9f3a21c7", "authorization.decision": "approved"})

s = span("card-controls-service", "evaluate_spend_controls", 145, auth, SpanKind.SERVER,
         **{"controls.velocity_ok": True, "controls.mcc_allowed": True}); s.end(ns(185))

fraud = span("fraud-service", "score_authorization", 190, auth, SpanKind.SERVER,
             **{"fraud.score": 0.04, "fraud.decision": "allow"})
m = span("model-serving", "infer_risk_model", 210, fraud, SpanKind.SERVER,
         **{"model.name": "auth-risk-gbm", "model.version": "v41"}); m.end(ns(340))
fraud.end(ns(360))

# The slow one
wallet = span("wallet-balance-service", "reserve_funds", 365, auth, SpanKind.SERVER,
              **{"wallet.id": "wal_51c0e8", "wallet.available_usd": 1290.55, "wallet.reserve_usd": 84.17})
db = span("wallet-balance-service", "SELECT wallet_balances FOR UPDATE", 375, wallet, SpanKind.CLIENT,
          **{"db.system": "postgresql", "db.operation.name": "SELECT",
             "db.query.text": "SELECT available FROM wallet_balances WHERE wallet_id = $1 FOR UPDATE",
             "db.lock_wait_ms": 3480, "db.lock.blocking_job": "ach-settlement-batch",
             "db.lock.blocking_rows": 18240})
db.add_event("lock.wait_started", {"lock.mode": "RowExclusiveLock"}, timestamp=ns(380))
db.add_event("lock.acquired", {"lock.wait_ms": 3480}, timestamp=ns(3860))
db.end(ns(3930))
wallet.end(ns(3950))

ledger = span("ledger-service", "post_authorization_hold", 3960, auth, SpanKind.SERVER, **{"ledger.entry_type": "hold"})
ins = span("ledger-service", "INSERT ledger_entries", 3975, ledger, SpanKind.CLIENT,
           **{"db.system": "postgresql", "db.operation.name": "INSERT"}); ins.end(ns(4100))
ledger.end(ns(4110))

hook = span("webhook-dispatcher", "enqueue issuing.authorization.created", 4115, auth, SpanKind.PRODUCER,
            **{"messaging.system": "kafka", "messaging.destination.name": "platform-webhooks"}); hook.end(ns(4170))

# Network stands in while the issuer is still working
net.add_event("issuer.timeout", {"issuer.timeout_ms": ISSUER_BUDGET_MS}, timestamp=ns(120 + ISSUER_BUDGET_MS))
net.add_event("stand_in.approved", {"stip.response_code": "00"}, timestamp=ns(4180))
net.end(ns(4240)); acq.end(ns(4270)); pos.end(ns(4300))

auth.end(ns(4195))
edge.add_event("response.discarded_by_network", {"late_by_ms": 90}, timestamp=ns(4210))
edge.set_status(Status(StatusCode.ERROR, "Issuer response after network timeout; stand-in approved"))
edge.end(ns(4210))

for p in providers.values(): p.shutdown()
print("trace_id:", format(pos.get_span_context().trace_id, "032x"))
