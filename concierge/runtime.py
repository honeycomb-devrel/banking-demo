"""Process-wide state of one generation run (random source, in-memory exporters, tracer providers) and the span helpers.

R, SPANS and LOGS are objects that are never rebound, so other modules can import them by name.
Seed R with R.seed(); set RUN_ID before the first span is created.
"""
import hashlib, json, math, random
from opentelemetry._logs import LogRecord
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.id_generator import IdGenerator
from opentelemetry.trace import SpanKind, Status, StatusCode, TraceFlags, set_span_in_context

from .catalog import BACKEND_VERSION


MS = 1_000_000
CLIENT, SERVER, INTERNAL, PRODUCER, CONSUMER = SpanKind.CLIENT, SpanKind.SERVER, SpanKind.INTERNAL, SpanKind.PRODUCER, SpanKind.CONSUMER
R = random.Random(1)  # traffic randomness; reseeded in generate()
BO = random.Random(1)  # back-office randomness (backoffice.py): a source of its own, so the conversations are the same with or without the back office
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


class Sink(SpanExporter):
    """Where the back-office spans go: SPANS, or a list while one process trace is built (backoffice.py keeps the trace only if it fits the window)."""
    def __init__(self): self.held = None
    def export(self, spans):
        if self.held is None:
            return SPANS.export(spans)
        self.held += spans
        return SpanExportResult.SUCCESS
    def shutdown(self): pass


SINK = Sink()


class BoIds(IdGenerator):  # ids of the back-office spans (and of the span the confirm tools put on a queue): they never draw from R
    def generate_span_id(self): return BO.getrandbits(64) or 1
    def generate_trace_id(self): return BO.getrandbits(128) or 1


_providers = {}
RUN_ID = "run-unset"  # the CLI sets this before the first span


def _res(attrs): return Resource.create({**attrs, "run.id": RUN_ID})
def provider(svc, bo=False):
    if (svc, bo) not in _providers:
        p = TracerProvider(resource=_res({"service.name": svc, "service.version": BACKEND_VERSION,
                                          "deployment.environment.name": "production",
                                          "host.name": hashlib.md5(svc.encode()).hexdigest()[:12],
                                          "host.arch": "arm64"}), id_generator=BoIds() if bo else Ids())
        p.add_span_processor(SimpleSpanProcessor(SINK if bo else SPANS))
        _providers[(svc, bo)] = p
    return _providers[(svc, bo)]
def reset_providers(): _providers.clear()
def tracer(svc, prov=None, bo=False): return (prov or provider(svc, bo)).get_tracer(svc)
def logger_for(attrs, scope):
    lp = LoggerProvider(resource=_res(attrs))
    lp.add_log_record_processor(SimpleLogRecordProcessor(LOGS))
    return lp.get_logger(scope)


def start(tr, name, kind, parent, s, attrs, links=None):
    return tr.start_span(name, context=set_span_in_context(parent) if parent else None, kind=kind,
                         attributes=attrs, start_time=s, links=links)


def end(sp, e, err=None, etype=None, stack=None):
    """Every span ends here with an explicit end time. err is the status message of a failed span; stack its stack trace, if it has one."""
    if err:
        sp.set_attribute("error.type", etype)
        sp.set_status(Status(StatusCode.ERROR, err))
        sp.add_event("exception", {"exception.type": etype, "exception.message": err, **({"exception.stacktrace": stack} if stack else {})}, timestamp=e)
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

