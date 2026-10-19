"""Send gen_ai evaluation results as OTel log records (event gen_ai.evaluation.result).

Each target is one invoke_agent Concierge span in Honeycomb env trading-system-app.
The 3 records (completeness, relevance, hallucination) are timed at the end of
that span and carry its trace and span ids.

Scores: completeness and relevance are 0..1, higher is better.
Hallucination is 0..1, lower is better (0 = no unsupported claims).

Needs TRADING_HONEYCOMB_API_KEY in .env (an ingest key for trading-system-app).
Usage: python3 emit_trading_evals.py <target> [--dry-run]     targets: add_cash, pending_trades
Each run sends new records; running a target twice duplicates them.
"""
import json, os, sys, time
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

JUDGE = {"evaluation.judge.type": "llm", "evaluation.judge.model": "claude-sonnet-4-5"}
# No gen_ai.operation.name here: a log record that says "invoke_agent" is counted by Honeycomb's
# conversation view as one more agent invocation (3 extra Concierge runs per target, at the same instant).
MODEL = {"gen_ai.agent.name": "Concierge",
         "gen_ai.provider.name": "anthropic", "gen_ai.request.model": "claude-haiku-4-5-20251001"}

TARGETS = {
    # "Add $400.00 to my account." -> TransfersSpecialist -> propose_transfer(in, 400) timed out at 8000 ms
    "add_cash": {
        "trace_id": 0xd53a526b520404a89e8fdd62301db393, "span_id": 0x4e8aa7d89937c2f8,
        "end_ns": 1792180313721999872 + 10058452345,  # invoke_agent start + duration
        "conversation": "0ced630a-fc7b-4c0b-8cda-4a7660cea572",
        "response_id": "msg_011Cg6VuTVXUYF6YZZeuwXvF",  # Concierge turn that chose the tool
        "evals": [
            ("completeness", 0.2, "fail",
             "The user asked to add $400.00. The agent extracted the correct direction (in) and amount (400) and "
             "delegated to TransfersSpecialist, but propose_transfer timed out after 8000 ms. No transfer "
             "proposal or confirmation was shown, no retry was attempted, and the user only saw "
             "'Something went wrong…' with no next step. The task was not completed."),
            ("relevance", 0.85, "pass",
             "Routing and tool choice match the request: ask_transfers_specialist, then propose_transfer with "
             "{direction: in, amount: 400}. Minor drift: the delegated question asked to 'show the transfer "
             "form' although the form was already open; the user had given both direction and amount."),
            ("hallucination", 0.0, "pass",
             "No unsupported claims. Tool arguments are grounded in the user's message (amount 400, deposit). "
             "The agent did not claim the transfer succeeded; the failure surfaced as an error. "
             "Earlier turns' portfolio figures came from tool data."),
        ]},
    # "Show my pending trades" -> TradesSpecialist -> list_pending_trades({}) timed out at 8000 ms
    "pending_trades": {
        "trace_id": 0x5c7331ad9ec09cc6c7fa519e1f4a9240, "span_id": 0x6352df22ebd7060f,
        "end_ns": 1792179441372000000 + 9656453740,  # invoke_agent start + duration
        "conversation": "1b6ee7a0-cd0e-4632-a414-f052559ae2f6",
        "response_id": "msg_011Cg6Uo9qMM9KVdMaUTmqpy",  # Concierge turn that chose the tool
        "evals": [
            ("completeness", 0.1, "fail",
             "The user asked to see pending trades. The agent routed to TradesSpecialist, which called "
             "list_pending_trades, but the tool timed out after 8000 ms. No trades, no count and no partial "
             "data were returned. For a read-only lookup the agent could have retried or said the trade list "
             "is unavailable; instead the user only saw 'Something went wrong…'. Nothing the user asked for "
             "was delivered."),
            ("relevance", 0.95, "pass",
             "Routing is exact: Concierge passed 'What are my pending trades?' to ask_trades_specialist, and "
             "TradesSpecialist called list_pending_trades with no arguments, which is the right tool for an "
             "unfiltered request. No drift from the user's intent."),
            ("hallucination", 0.0, "pass",
             "No unsupported claims. The agent did not invent trades or say there were none; the tool "
             "failure surfaced as an error. The delegated question restates the user's request faithfully."),
        ]},
}

args = [a for a in sys.argv[1:] if not a.startswith("--")]
if len(args) != 1 or args[0] not in TARGETS:
    raise SystemExit(f"Usage: python3 emit_trading_evals.py <{'|'.join(TARGETS)}> [--dry-run]")
T = TARGETS[args[0]]
COMMON = {"gen_ai.conversation.id": T["conversation"], "gen_ai.response.id": T["response_id"], **MODEL, **JUDGE}
EVALS = [{"gen_ai.evaluation.name": n, "gen_ai.evaluation.score.value": v,
          "gen_ai.evaluation.score.label": lbl, "gen_ai.evaluation.explanation": x}
         for n, v, lbl, x in T["evals"]]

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

for e in EVALS:
    logger.emit(LogRecord(
        timestamp=T["end_ns"], observed_timestamp=time.time_ns(),
        trace_id=T["trace_id"], span_id=T["span_id"], trace_flags=TraceFlags(TraceFlags.SAMPLED),
        event_name="gen_ai.evaluation.result", severity_number=SeverityNumber.INFO, severity_text="INFO",
        body=f"{e['gen_ai.evaluation.name']}: {e['gen_ai.evaluation.score.label']} "
             f"({e['gen_ai.evaluation.score.value']})",
        attributes={"event.name": "gen_ai.evaluation.result", **COMMON, **e}))
provider.shutdown()
print("sent", len(EVALS), "evaluation log records")
