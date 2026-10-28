"""Offline checks on generated spans and log records (rules R1-R15, OBJECTIVES.md O3). Run before anything is sent. R10-R15 are the back office (issues #35 and #43)."""
import json
from collections import defaultdict
from opentelemetry.trace import StatusCode

from common.timeutil import MIN
from .catalog import TOOL_LIMIT_MS
from .processes import ticket_state
from .runtime import LOGS, MS, SPANS, ms

HANGUP_MS = 1000  # a server span under the client root may end this long after the root: the client hung up and the server found out later


def norm_span(s):
    ctx = s.get_span_context()
    return {"tid": ctx.trace_id, "sid": ctx.span_id, "pid": s.parent.span_id if s.parent else None, "name": s.name,
            "svc": s.resource.attributes["service.name"], "start": s.start_time, "end": s.end_time,
            "kind": s.kind.name, "a": dict(s.attributes), "err": s.status.status_code == StatusCode.ERROR,
            "links": [(l.context.trace_id, l.context.span_id) for l in s.links]}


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
    errs += back_office(spans, by_trace, roots)
    for r in logs:
        if r["a"].get("gen_ai.operation.name") in ("invoke_agent", "chat", "execute_tool"):
            errs.append("R7 log record carries gen_ai.operation.name=" + r["a"]["gen_ai.operation.name"])
    for x in [s["a"] for s in spans] + [r["a"] for r in logs] + [{"b": r["body"]} for r in logs]:
        if "moov" in json.dumps(x, default=str).lower():
            errs.append("R8 forbidden word in telemetry")
    return errs


def back_office(spans, by_trace, roots):
    """R10-R15: the processes behind the confirm tools are traces of their own that only link back to the queue put that caused them.
    R10 a back-office trace never shares a trace id with an agentic trace and has no gen_ai.* attribute. R11 a consumer starts after the producer span it
    links to ends, and queue.wait_ms is that gap. R12 attempt n+1 starts after attempt n ends. R13 a ticket has at most one first-attempt processing trace.
    R14 a status request starts after the queue put, reports the state the processing traces say at that time, and the place in the queue never rises.
    R15 (issue #43) the same for the agent: a check_ticket call is linked to the queue put, starts after it, and its state is what the processing traces say at the
    moment its backend reads the ticket; it puts nothing on a queue."""
    errs, by_id = [], {(s["tid"], s["sid"]): s for s in spans}
    first, attempts, polls, checks = defaultdict(list), defaultdict(list), defaultdict(list), []
    for tid, ss in by_trace.items():
        bo = [s for s in ss if "bo.process" in s["a"]]
        if bo and (any(k.startswith("gen_ai.") for s in ss for k in s["a"]) or any(s["name"].startswith("invoke_agent") for s in ss)):
            errs.append(f"R10 trace of {bo[0]['a']['bo.process']} is agentic or carries gen_ai.* attributes")
        for s in ss:
            if s["pid"] is None and s.get("kind") == "CONSUMER":
                a = s["a"]
                for lt in s.get("links", [])[:1]:
                    prod = by_id.get(lt)
                    if prod is None:
                        errs.append(f"R11 {s['name']} links to a span that is not in the data")
                    elif "queue.wait_ms" in a:
                        if s["start"] < prod["end"]:
                            errs.append(f"R11 {s['name']} starts before the producer span it links to ends")
                        elif abs(a["queue.wait_ms"] * MS - (s["start"] - prod["end"])) > 2000:
                            errs.append(f"R11 {s['name']} queue.wait_ms {a['queue.wait_ms']} is not the gap to its producer span")
                    if a.get("queue.attempt", 1) > 1 and prod is not None:
                        prev = roots.get(prod["tid"])
                        if not prev or prev["a"].get("queue.attempt") != a["queue.attempt"] - 1 or s["start"] < prev["end"]:
                            errs.append(f"R12 {s['name']} attempt {a['queue.attempt']} does not follow attempt {a['queue.attempt'] - 1}")
                if "ticket.id" in a and not a.get("queue.duplicate") and "queue.outcome" in a:
                    attempts[a["ticket.id"]].append((s["start"], s["end"], a["queue.outcome"]))
                    if a.get("queue.attempt", 1) == 1:
                        first[a["ticket.id"]].append(s)
            if s["pid"] is None and s["a"].get("bo.process") == "ticket_status":
                polls[s["a"]["ticket.id"]].append(s)
            if s["name"] == "GET /v1/tickets/{ticket_id}" and s["kind"] == "SERVER" and "ticket.state" in s["a"]:
                checks.append(s)
    for tid, ss in first.items():
        if len(ss) > 1:
            errs.append(f"R13 ticket {tid} has {len(ss)} first-attempt processing traces")
    for tid, ps in polls.items():
        last = None
        for p in sorted(ps, key=lambda x: x["start"]):
            prod = by_id.get(p["links"][0]) if p.get("links") else None
            if prod is None or p["start"] < prod["end"]:
                errs.append(f"R14 status request of {tid} starts before the queue put")
                continue
            read = next(s for s in by_trace[p["tid"]] if s["name"] == "ticket.status")
            want = ticket_state(attempts.get(tid, []), read["start"])
            if p["a"]["ticket.state"] != want:
                errs.append(f"R14 status request of {tid} says {p['a']['ticket.state']}, the processing says {want}")
            pos = p["a"].get("queue.position") if p["a"]["ticket.state"] == "queued" else None
            if pos is not None:
                if last is not None and pos > last:
                    errs.append(f"R14 queue position of {tid} rises from {last} to {pos}")
                last = pos
    for c in checks:                                    # R15
        prod = by_id.get(c["links"][0]) if c.get("links") else None
        tid = c["a"]["ticket.id"]
        if prod is None or c["start"] < prod["end"]:
            errs.append(f"R15 check_ticket of {tid} is not linked to a queue put that ended before it")
        elif c["a"]["ticket.state"] != ticket_state(attempts.get(tid, []), c["start"]):
            errs.append(f"R15 check_ticket of {tid} says {c['a']['ticket.state']}, the processing says {ticket_state(attempts.get(tid, []), c['start'])}")
        if any(s["kind"] == "PRODUCER" and s["a"].get("ticket.id") == tid for s in by_trace[c["tid"]] if s["sid"] != (prod or {}).get("sid")):
            errs.append(f"R15 check_ticket of {tid} put a message on a queue")
    return errs


def collect():
    return [norm_span(s) for s in SPANS.get_finished_spans()], [norm_log(r) for r in LOGS.get_finished_logs()]

