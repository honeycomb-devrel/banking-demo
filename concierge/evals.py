"""Evaluation log records (LLM judge). They are stamped at the end of the Concierge run they score, so they show on its timeline."""
from opentelemetry._logs import LogRecord, SeverityNumber
from opentelemetry.trace import TraceFlags

from . import beats
from .catalog import AGENT_BUG_OUTCOME, BACKEND_VERSION, MODEL, PROVIDER, RUNAWAY_OUTCOME
from .runtime import R, logger_for, ms


EVAL_JUDGE = {"evaluation.judge.type": "llm", "evaluation.judge.model": "claude-sonnet-4-5"}


def emit_evals(turn):
    """Three evaluation records (0..1, higher is better; hallucination 1 = no unsupported claims) stamped at the end of the Concierge run (the real judge time is evaluation.judged_at_unix_nano).
    No gen_ai.operation.name (README pitfall 1)."""
    o, p = turn.outcome, turn.plan
    ok = lambda lo, hi: round(R.uniform(lo, hi), 2)
    if o == RUNAWAY_OUTCOME:  # the Concierge answered, but not with the valuations
        comp, rel, hal = ok(.1, .3), ok(.8, .95), 1.0
    elif o == AGENT_BUG_OUTCOME:  # both agents answered, but with an apology
        comp, rel, hal = ok(0, .2), ok(.8, .95), 1.0
    elif o == "tool_timeout_recovered" and p["tool"]:
        comp, rel, hal = ok(.3, .5), ok(.8, .95), 1.0
    else:
        comp, rel, hal = ok(.85, 1), ok(.85, 1), (ok(.3, .6) if (R.random() < beats.hallucination(turn.t0, .08) and not p["agent"]) else 1.0)
    why = {"completeness": f"The agent {'completed' if comp >= .7 else 'did not complete'} the request ({p['step']}). Outcome: {o}.",
           "relevance": f"Routing and tool choice {'match' if rel >= .7 else 'drift from'} the request: {p['agent'] or 'answered directly'}.",
           "hallucination": "No unsupported claims." if hal >= .7 else "The answer states generic figures not grounded in any tool result."}
    t = turn.agent_span.end_time
    judged = t + ms(R.uniform(2000, 8000))
    ctx = turn.agent_span.get_span_context()
    lg = logger_for({"service.name": "concierge-evals", "service.version": BACKEND_VERSION, "deployment.environment.name": "production"},
                    "concierge.evaluations")
    for nm, v in (("completeness", comp), ("relevance", rel), ("hallucination", hal)):
        good = v >= .7   # 1 = fully grounded for hallucination too
        a = {"event.name": "gen_ai.evaluation.result", "gen_ai.conversation.id": turn.conv["id"], "gen_ai.agent.name": "Concierge",
             "gen_ai.provider.name": PROVIDER, "gen_ai.request.model": MODEL, "gen_ai.evaluation.name": nm,
             "gen_ai.evaluation.score.value": v, "gen_ai.evaluation.score.label": "pass" if good else "fail",
             "gen_ai.evaluation.explanation": why[nm], "evaluation.judged_at_unix_nano": judged, **EVAL_JUDGE}
        lg.emit(LogRecord(timestamp=t, observed_timestamp=t, trace_id=ctx.trace_id, span_id=ctx.span_id,
                          trace_flags=TraceFlags(TraceFlags.SAMPLED), event_name="gen_ai.evaluation.result",
                          severity_number=SeverityNumber.INFO, severity_text="INFO", body=f"{nm}: {a['gen_ai.evaluation.score.label']} ({v})", attributes=a))

