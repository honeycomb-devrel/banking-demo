"""Offline checks on generated spans and log records (rules R1-R9, OBJECTIVES.md O3). Run before anything is sent."""
import json
from collections import defaultdict
from opentelemetry.trace import StatusCode

from common.timeutil import MIN
from .catalog import TOOL_LIMIT_MS
from .runtime import LOGS, MS, SPANS, ms

HANGUP_MS = 1000  # a server span under the client root may end this long after the root: the client hung up and the server found out later


def norm_span(s):
    ctx = s.get_span_context()
    return {"tid": ctx.trace_id, "sid": ctx.span_id, "pid": s.parent.span_id if s.parent else None, "name": s.name,
            "svc": s.resource.attributes["service.name"], "start": s.start_time, "end": s.end_time,
            "kind": s.kind.name, "a": dict(s.attributes), "err": s.status.status_code == StatusCode.ERROR}


def norm_log(r):
    r = getattr(r, "log_record", r)
    return {"ts": r.timestamp, "a": dict(r.attributes), "body": r.body}


def hangup(s):
    """The one agent run that may end without an answer: the one the client gave up on (the user cancelled the request)."""
    return s["a"].get("app.scenario") == "client_abandoned"


def outlives(s):
    """The one span that may end after its parent: the DB query of a tool call that was cancelled at its time limit."""
    return bool(s["a"].get("app.outlived_cancelled_parent")) and "db.system.name" in s["a"]


def validate(spans, logs, lo, hi):
    """spans: list of dicts from norm_span. Returns error strings, each starting with its rule id."""
    errs, by_trace = [], defaultdict(list)
    for s in spans:
        by_trace[s["tid"]].append(s)
        if s["end"] is None:
            errs.append(f"R1 {s['name']}: no end time")
        elif s["end"] < s["start"] or s["end"] - s["start"] > 10 * MIN:
            errs.append(f"R1 {s['name']}: bad duration {(s['end'] - s['start']) / MS:.0f} ms")
        elif s["start"] < lo or s["end"] > hi:
            errs.append(f"R1 {s['name']}: outside window")
    for r in logs:  # evaluation records and feedback events are stamped at the end of their span, so they must be inside the window too
        if r["ts"] is None or not lo <= r["ts"] <= hi:
            errs.append(f"R1 log record {r['a'].get('gen_ai.evaluation.name') or r['a'].get('event.name')}: outside window")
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
                elif s["start"] < par["start"] or (s["end"] > par["end"] + (ms(HANGUP_MS) if par["pid"] is None and s.get("kind") == "SERVER" else 0) and not outlives(s)):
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
                if root and min(s["end"], root["end"]) - s["start"] > root["end"] - root["start"]:  # a hang-up overhang is R2's business
                    errs.append(f"R3 {s['name']} is longer than its root span")
                if "gen_ai.output.messages" not in s["a"] and not hangup(s):
                    errs.append(f"R9 {s['name']} has no answer (gen_ai.output.messages)")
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
            if b["start"] - a["end"] > 5 * MIN:
                errs.append(f"R6 conversation {cid[:8]} idle gap {(b['start'] - a['end']) / MIN:.1f} min")
    for r in logs:
        if r["a"].get("gen_ai.operation.name") in ("invoke_agent", "chat", "execute_tool"):
            errs.append("R7 log record carries gen_ai.operation.name=" + r["a"]["gen_ai.operation.name"])
    for x in [s["a"] for s in spans] + [r["a"] for r in logs] + [{"b": r["body"]} for r in logs]:
        if "moov" in json.dumps(x, default=str).lower():
            errs.append("R8 forbidden word in telemetry")
    return errs


def collect():
    return [norm_span(s) for s in SPANS.get_finished_spans()], [norm_log(r) for r in LOGS.get_finished_logs()]

