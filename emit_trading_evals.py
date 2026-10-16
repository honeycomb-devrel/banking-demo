"""Send 3 gen_ai evaluation results as OTel log records (event gen_ai.evaluation.result).

Target: Honeycomb env trading-system-app, the "Add $400.00 to my account." turn.
  trace   d53a526b520404a89e8fdd62301db393
  span    4e8aa7d89937c2f8  (invoke_agent Concierge)
  conversation 0ced630a-fc7b-4c0b-8cda-4a7660cea572

What the agent did: Concierge delegated to TransfersSpecialist, which called
propose_transfer(direction=in, amount=400). The tool timed out after 8,000 ms
(ToolTimeoutError) and the app showed "Something went wrong…".

Scores: completeness and relevance are 0..1, higher is better.
Hallucination is 0..1, lower is better (0 = no unsupported claims).

Needs TRADING_HONEYCOMB_API_KEY in .env (an ingest key for trading-system-app).
Usage: python3 emit_trading_evals.py [--dry-run]
"""
import datetime as dt, json, os, sys, time
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.trace import TraceFlags
from opentelemetry._logs import LogRecord, SeverityNumber

for line in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip("\"'"))

TRACE_ID = 0xd53a526b520404a89e8fdd62301db393
SPAN_ID = 0x4e8aa7d89937c2f8
CONVERSATION = "0ced630a-fc7b-4c0b-8cda-4a7660cea572"
# invoke_agent Concierge ended 2026-10-16T19:52:03.780Z; evals run right after
EVAL_TIME_NS = int(dt.datetime(2026, 10, 16, 19, 52, 5, tzinfo=dt.timezone.utc).timestamp() * 1e9)

COMMON = {"gen_ai.conversation.id": CONVERSATION, "gen_ai.agent.name": "Concierge",
          "gen_ai.operation.name": "invoke_agent", "gen_ai.provider.name": "anthropic",
          "gen_ai.request.model": "claude-haiku-4-5-20251001",
          "gen_ai.response.id": "msg_011Cg6VuTVXUYF6YZZeuwXvF",  # Concierge turn that chose the tool
          "evaluation.judge.type": "llm", "evaluation.judge.model": "claude-sonnet-4-5"}

EVALS = [
    {"gen_ai.evaluation.name": "completeness", "gen_ai.evaluation.score.value": 0.2,
     "gen_ai.evaluation.score.label": "fail",
     "gen_ai.evaluation.explanation": (
         "The user asked to add $400.00. The agent extracted the correct direction (in) and amount (400) and "
         "delegated to TransfersSpecialist, but propose_transfer timed out after 8000 ms. No transfer "
         "proposal or confirmation was shown, no retry was attempted, and the user only saw "
         "'Something went wrong…' with no next step. The task was not completed.")},
    {"gen_ai.evaluation.name": "relevance", "gen_ai.evaluation.score.value": 0.85,
     "gen_ai.evaluation.score.label": "pass",
     "gen_ai.evaluation.explanation": (
         "Routing and tool choice match the request: ask_transfers_specialist, then propose_transfer with "
         "{direction: in, amount: 400}. Minor drift: the delegated question asked to 'show the transfer "
         "form' although the form was already open; the user had given both direction and amount.")},
    {"gen_ai.evaluation.name": "hallucination", "gen_ai.evaluation.score.value": 0.0,
     "gen_ai.evaluation.score.label": "pass",
     "gen_ai.evaluation.explanation": (
         "No unsupported claims. Tool arguments are grounded in the user's message (amount 400, deposit). "
         "The agent did not claim the transfer succeeded; the failure surfaced as an error. "
         "Earlier turns' portfolio figures came from tool data.")},
]

if "--dry-run" in sys.argv:
    for e in EVALS:
        print(json.dumps({**COMMON, **e}, indent=2))
    raise SystemExit(0)

key = os.environ.get("TRADING_HONEYCOMB_API_KEY")
if not key:
    raise SystemExit("Add TRADING_HONEYCOMB_API_KEY (trading-system-app ingest key) to .env")
endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "https://api.honeycomb.io").rstrip("/") + "/v1/logs"

provider = LoggerProvider(resource=Resource.create({"service.name": "concierge-backend",
                                                    "deployment.environment.name": "production"}))
provider.add_log_record_processor(SimpleLogRecordProcessor(
    OTLPLogExporter(endpoint=endpoint, headers={"x-honeycomb-team": key})))
logger = provider.get_logger("concierge.evaluations")

for i, e in enumerate(EVALS):
    logger.emit(LogRecord(
        timestamp=EVAL_TIME_NS + i * 1_000_000, observed_timestamp=time.time_ns(),
        trace_id=TRACE_ID, span_id=SPAN_ID, trace_flags=TraceFlags(TraceFlags.SAMPLED),
        event_name="gen_ai.evaluation.result", severity_number=SeverityNumber.INFO, severity_text="INFO",
        body=f"{e['gen_ai.evaluation.name']}: {e['gen_ai.evaluation.score.label']} "
             f"({e['gen_ai.evaluation.score.value']})",
        attributes={"event.name": "gen_ai.evaluation.result", **COMMON, **e}))
provider.shutdown()
print("sent", len(EVALS), "evaluation log records")
