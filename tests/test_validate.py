"""The offline span checker (rules R1-R15, OBJECTIVES.md O3; R10-R15 are the back office, issues #35 and #43).

Each rule gets a minimal valid trace, then one deliberate break, and the values on both sides of its limit.
Spans are the plain dicts that concierge.validate.norm_span produces (times in ns).
"""
import pytest

from common.timeutil import MIN
from concierge.validate import validate

MS = 1_000_000
HOUR = 60 * MIN


def span(sid, name, start_ms, end_ms, parent=None, tid=1, svc="svc", err=False, **attrs):
    if name.startswith("invoke_agent"):
        attrs.setdefault("gen_ai.output.messages", "[]")   # an agent run answers; R9 tests remove it
    return {"tid": tid, "sid": sid, "pid": parent, "name": name, "svc": svc, "err": err, "a": attrs, "kind": attrs.pop("kind", "INTERNAL"), "links": attrs.pop("links", []),
            "start": None if start_ms is None else start_ms * MS, "end": None if end_ms is None else end_ms * MS}


def good_trace(tid=1, conv="c1", t0=0, base=100):
    """Client root -> API -> Concierge run -> one chat. t0 is in ms. Span ids start at `base`."""
    return [span(base, "POST", t0, t0 + 1000, tid=tid, svc="concierge-android"),
            span(base + 1, "POST /chat", t0 + 10, t0 + 990, base, tid=tid),
            span(base + 2, "invoke_agent Concierge", t0 + 20, t0 + 980, base + 1, tid=tid,
                 **{"gen_ai.agent.name": "Concierge", "gen_ai.conversation.id": conv}),
            span(base + 3, "chat m", t0 + 20, t0 + 980, base + 2, tid=tid)]


def rules(spans, logs=(), lo=0, hi=HOUR):
    return sorted({e.split()[0] for e in validate(spans, list(logs), lo, hi)})


def test_valid_trace_has_no_errors():
    assert validate(good_trace(), [], 0, HOUR) == []


class TestR1Timing:
    def test_missing_end(self):
        t = good_trace(); t[3]["end"] = None
        assert rules(t) == ["R1"]

    def test_end_before_start(self):
        t = good_trace(); t[3]["end"] = t[3]["start"] - 1
        assert rules(t) == ["R1"]

    def test_span_longer_than_ten_minutes(self):
        t = [span(1, "POST", 0, 10 * 60 * 1000 + 1, svc="concierge-android")]
        assert rules(t) == ["R1"]
        t[0]["end"] = 10 * MIN
        assert rules(t) == []

    def test_outside_window_on_either_side(self):
        assert rules(good_trace(t0=5), lo=10 * MS) == ["R1"]
        assert rules(good_trace(t0=0), hi=999 * MS) == ["R1"]


    def test_log_record_must_be_inside_the_window_on_both_sides(self):
        """An evaluation record or a feedback event stamped after the window end would land in the next day's window."""
        record = lambda ts: [log({"gen_ai.evaluation.name": "relevance"}, ts=ts)]
        assert rules(good_trace(), record(0)) == [] and rules(good_trace(), record(HOUR)) == []      # both edges are inside
        assert rules(good_trace(), record(HOUR + 1)) == ["R1"]
        assert rules(good_trace(), record(5), lo=10) == ["R1"]
        assert rules(good_trace(), record(None)) == ["R1"]


class TestR2ParentChild:
    def test_child_starts_before_parent(self):
        t = good_trace(); t[3]["start"] = t[2]["start"] - 1
        assert rules(t) == ["R2"]

    def test_child_ends_after_parent(self):
        t = good_trace(); t[3]["end"] = t[2]["end"] + 1
        assert "R2" in rules(t)

    def test_only_a_tagged_db_span_may_outlive_its_parent(self):
        def trace(**attrs):
            t = good_trace()
            t.append(span(110, "SELECT holdings", 30, t[1]["end"] // MS + 120_000, 101, **attrs))   # child of POST /chat, ends two minutes after it
            return t
        db = {"db.system.name": "postgresql", "app.outlived_cancelled_parent": True}
        assert rules(trace(**db), hi=HOUR) == []
        assert rules(trace(**{"db.system.name": "postgresql"})) == ["R2"]          # a DB span without the tag
        assert rules(trace(**{"app.outlived_cancelled_parent": True})) == ["R2"]   # the tag on a span that is not a DB span

    def test_missing_parent(self):
        t = good_trace(); t[1]["pid"] = 999
        assert rules(t) == ["R2"]

    def hung_up(self, after_ms):
        """The client gives up at 1000 ms; the API span (SERVER, under the root) and the agent end after_ms later."""
        t = good_trace()
        t[1]["kind"] = "SERVER"
        t[1]["end"] = t[2]["end"] = t[3]["end"] = t[0]["end"] + after_ms * MS
        return t

    def test_server_span_may_end_up_to_a_second_after_the_client_root(self):
        assert rules(self.hung_up(1000), hi=2 * HOUR) == []

    def test_server_span_ending_more_than_a_second_after_the_client_root(self):
        assert rules(self.hung_up(1001)) == ["R2"]

    def test_a_non_server_child_may_not_end_after_the_client_root(self):
        t = self.hung_up(100); t[1]["kind"] = "INTERNAL"
        assert rules(t) == ["R2"]


class TestR3AgentTiming:
    def agent_ending_after_child(self, gap_ms):
        t = good_trace()
        t[3]["end"] = 900 * MS                        # last child ends at 900 ms
        t[2]["end"] = 900 * MS + gap_ms * MS          # the agent ends gap_ms later
        return t

    def test_agent_may_outlast_its_last_child_by_50_ms(self):
        assert rules(self.agent_ending_after_child(50)) == []

    def test_agent_ending_51_ms_after_its_last_child(self):
        assert rules(self.agent_ending_after_child(51)) == ["R3"]

    def test_agent_longer_than_the_root_span(self):
        t = good_trace(); t[2]["start"] = t[0]["start"] - 50 * MS  # 1030 ms against a 1000 ms root
        assert "R3" in rules(t, lo=-HOUR)


class TestR4DuplicateAgents:
    def run(self, a, b, retry=False):
        t = good_trace()
        attrs = {"gen_ai.agent.name": "PortfolioSpecialist", "gen_ai.conversation.id": "c1"}
        t += [span(10, "invoke_agent PortfolioSpecialist", *a, parent=102, **attrs),
              span(11, "invoke_agent PortfolioSpecialist", *b, parent=102, **({**attrs, "app.retry": True} if retry else attrs))]
        for s in t[-2:]:
            t.append(span(s["sid"] + 10, "chat m", s["start"] // MS, s["end"] // MS, s["sid"]))
        return rules(t)

    def test_overlapping_runs_of_one_agent(self):
        assert self.run((100, 500), (400, 800), retry=True) == ["R4"]

    def test_second_run_without_a_retry_marker(self):
        assert self.run((100, 400), (500, 800)) == ["R4"]

    def test_real_retry_after_the_first_run_ends(self):
        assert self.run((100, 400), (400, 800), retry=True) == []


class TestR5ToolTimeout:
    def trace(self, dur_ms, name="get_portfolio_breakdown", after_ms=None, child_inside=False):
        t = good_trace()
        t[3]["end"] = 100 * MS                                    # the first chat ends at 100 ms
        t.append(span(20, f"execute_tool {name}", 100, 100 + dur_ms, 102, err=True,
                      **{"gen_ai.tool.name": name, "error.type": "ToolTimeoutError"}))
        end = 100 + dur_ms
        if child_inside:
            t.append(span(21, "GET", 150, 200, 20))
        t[2]["end"] = t[1]["end"] = t[0]["end"] = (end + 50) * MS
        t[2]["end"] = (end + 20) * MS
        t.append(span(22, "chat m", after_ms if after_ms is not None else end, end + 20, 102))
        return t

    @pytest.mark.parametrize("dur,ok", [(8000, True), (7600, True), (8400, True), (7599, False), (8401, False), (5000, False)])
    def test_duration_must_be_within_5_percent_of_the_8000_ms_limit(self, dur, ok):
        assert (rules(self.trace(dur)) == []) is ok

    def test_a_span_starting_before_the_timeout_ends_is_flagged(self):
        assert rules(self.trace(8000, after_ms=100 + 7999)) == ["R5"]

    def test_children_of_the_timeout_span_may_start_inside_it(self):
        assert rules(self.trace(8000, child_inside=True)) == []

    def test_the_outer_ask_tool_is_not_held_to_the_tool_limit(self):
        # when a timeout fails the turn, the ask_* tool span carries the error but lasts the whole turn
        assert rules(self.trace(3000, name="ask_portfolio_specialist")) == []


class TestR6ConversationGaps:
    def two_turns(self, gap_ms, conv2="c1"):
        return good_trace(tid=1, conv="c1", t0=0, base=100) + good_trace(tid=2, conv=conv2, t0=1000 + gap_ms, base=200)

    def test_five_minutes_is_the_longest_allowed_gap(self):
        assert rules(self.two_turns(5 * 60 * 1000)) == []
        assert rules(self.two_turns(5 * 60 * 1000 + 1)) == ["R6"]

    def test_turns_of_one_conversation_must_not_overlap(self):
        assert rules(self.two_turns(-1)) == ["R6"]

    def test_a_different_conversation_id_starts_fresh(self):
        assert rules(self.two_turns(30 * 60 * 1000, conv2="c2")) == []


class TestR9EveryAgentAnswers:
    def agent(self, **attrs):
        t = good_trace()
        t[2]["a"] = {**{k: v for k, v in t[2]["a"].items() if k != "gen_ai.output.messages"}, **attrs}
        return t

    def test_agent_run_with_an_answer_passes(self):
        assert rules(good_trace()) == []

    def test_agent_run_without_an_answer_is_flagged_even_when_it_failed(self):
        assert rules(self.agent()) == ["R9"]
        t = self.agent(**{"error.type": "ToolTimeoutError"}); t[2]["err"] = True
        assert rules(t) == ["R9"]

    def test_only_the_run_the_client_gave_up_on_may_have_no_answer(self):
        assert rules(self.agent(**{"app.scenario": "client_abandoned"})) == []
        assert rules(self.agent(**{"app.scenario": "timeout"})) == ["R9"]


def log(a=None, body="", ts=HOUR // 2):
    return {"ts": ts, "a": a or {}, "body": body}


class TestR7R8Logs:
    @pytest.mark.parametrize("op", ["invoke_agent", "chat", "execute_tool"])
    def test_log_record_must_not_look_like_an_agent_operation(self, op):
        assert rules(good_trace(), [log({"gen_ai.operation.name": op})]) == ["R7"]

    def test_evaluation_log_without_an_operation_is_fine(self):
        logs = [log({"gen_ai.evaluation.name": "relevance"}, "relevance: pass (0.9)")]
        assert rules(good_trace(), logs) == []

    @pytest.mark.parametrize("where", ["span", "log attribute", "log body"])
    @pytest.mark.parametrize("word", ["moov", "MOOV Inc"])
    def test_forbidden_word_anywhere_in_telemetry(self, where, word):
        t, logs = good_trace(), [log()]
        if where == "span":
            t[3]["a"]["note"] = word
        elif where == "log attribute":
            logs[0]["a"]["note"] = word
        else:
            logs[0]["body"] = word
        assert rules(t, logs) == ["R8"]


def producer(sid=50, tid=1, t_end=970):
    """The queue put a confirm tool does inside an agentic trace (a PRODUCER span in the tool backend, here under the chat span at 20-980 ms)."""
    return span(sid, "publish orders", t_end - 4, t_end, 103, tid=tid, svc="trades-service", kind="PRODUCER", **{"ticket.id": "TKT-1"})


def worker_trace(tid=2, t0=1500, wait=530, attempt=1, outcome="completed", link=(1, 50), ticket="TKT-1", base=200, **attrs):
    """What a queue worker does with a ticket: one CONSUMER root that links to the queue put, with a child. times in ms."""
    a = {"ticket.id": ticket, "bo.process": "order_execution", "queue.wait_ms": wait, "queue.attempt": attempt, "queue.outcome": outcome, "links": [link], "kind": "CONSUMER", **attrs}
    return [span(base, "process orders", t0, t0 + 300, tid=tid, svc="order-router", **a),
            span(base + 1, "order.validate", t0 + 10, t0 + 50, base, tid=tid, svc="order-router")]


def poll(tid=3, t0=3000, state="completed", ticket="TKT-1", base=300, **attrs):
    """One status request of the app: the client root (linked to the queue put) and the service's read of the ticket store at t0 + 60."""
    return [span(base, "GET", t0, t0 + 200, tid=tid, svc="concierge-android", **{"bo.process": "ticket_status", "ticket.id": ticket, "ticket.state": state, "links": [(1, 50)], "kind": "CLIENT", **attrs}),
            span(base + 1, "ticket.status", t0 + 60, t0 + 100, base, tid=tid, svc="ticket-status-service", kind="SERVER")]


def backoffice(*groups, lo=0, hi=HOUR):
    return rules(good_trace() + [producer()] + [x for g in groups for x in g], lo=lo, hi=hi)


class TestBackOffice:
    def test_a_worker_trace_and_a_status_request_that_fit_pass(self):
        assert backoffice(worker_trace(), poll(t0=3000)) == []

    def test_r10_a_process_trace_that_is_agentic_or_has_gen_ai_attributes_fails(self):
        w = worker_trace()
        w[1]["a"]["gen_ai.operation.name"] = "chat"
        assert backoffice(w) == ["R10"]
        w = worker_trace()
        inside = span(900, "order.validate", 100, 200, 103, svc="order-router", **{"bo.process": "order_execution"})   # a back-office span in the agentic trace itself
        assert rules(good_trace() + [inside]) == ["R10"]

    def test_r11_a_consumer_starts_after_the_producer_it_links_to_and_waits_the_gap(self):
        assert backoffice(worker_trace(t0=1500, wait=530)) == []
        assert backoffice(worker_trace(t0=969, wait=0)) == ["R11"]            # starts before the queue put ends (970)
        assert backoffice(worker_trace(t0=1500, wait=900)) == ["R11"]         # queue.wait_ms is not the gap (530 ms)
        assert backoffice(worker_trace(link=(1, 999))) == ["R11"]             # links to a span that does not exist

    def test_r12_attempt_n_plus_1_follows_attempt_n(self):
        first = worker_trace(tid=2, t0=1500, attempt=1, outcome="retry", base=200)
        retry_put = span(210, "publish orders.retry", 1790, 1795, 200, tid=2, svc="order-router", kind="PRODUCER")
        second = lambda t0: worker_trace(tid=4, t0=t0, wait=t0 - 1795, attempt=2, link=(2, 210), base=400)
        assert backoffice(first + [retry_put], second(3000)) == []
        assert backoffice(first + [retry_put], second(1796)) == ["R12"]       # starts before attempt 1 ended (1800)
        skipped = worker_trace(tid=4, t0=3000, wait=3000 - 1795, attempt=3, link=(2, 210), base=400)
        assert backoffice(first + [retry_put], skipped) == ["R12"]            # attempt 3 after attempt 1

    def test_r13_a_ticket_has_one_first_attempt_processing_trace(self):
        again = worker_trace(tid=4, t0=2500, wait=1530, base=400)
        assert backoffice(worker_trace(), again) == ["R13"]
        dup = worker_trace(tid=4, t0=2500, wait=1530, base=400, **{"queue.duplicate": True})
        assert backoffice(worker_trace(), dup) == []                          # a duplicate delivery is dropped, not a second run

    def test_r14_a_status_request_reports_what_the_processing_says_then(self):
        w = worker_trace(t0=1500)                                             # processing from 1500 to 1800
        assert backoffice(w, poll(t0=3000, state="completed")) == []
        assert backoffice(w, poll(t0=3000, state="queued")) == ["R14"]        # the work is done
        assert backoffice(w, poll(t0=1000, state="queued")) == []             # before the worker took it (the read is at 1060)
        assert backoffice(w, poll(t0=1420, state="queued")) == []             # the read is at 1480, 20 ms before the worker starts
        assert backoffice(w, poll(t0=1450, state="processing")) == []         # the read is at 1510, during the work
        assert backoffice(w, poll(t0=1450, state="queued")) == ["R14"]

    def test_r14_a_status_request_cannot_start_before_the_queue_put(self):
        assert backoffice(worker_trace(), poll(t0=900)) == ["R14"]            # the put ends at 970

    def test_r14_the_place_in_the_queue_never_rises(self):
        a = poll(tid=3, t0=1100, state="queued", base=300, **{"queue.position": 4})
        b = lambda pos: poll(tid=5, t0=1300, state="queued", base=500, **{"queue.position": pos})
        w = worker_trace(t0=1900, wait=930)
        assert backoffice(w, a, b(2)) == []
        assert backoffice(w, a, b(7)) == ["R14"]


def check(tid=6, t0=3000, state="completed", ticket="TKT-1", base=600, links=((1, 50),)):
    """A check_ticket call inside an agentic turn: the ticket-status-service span that reads the ticket at t0, linked to the queue put. times in ms."""
    return [span(base, "POST", t0 - 50, t0 + 250, tid=tid, svc="concierge-android"),
            span(base + 1, "GET /v1/tickets/{ticket_id}", t0, t0 + 100, base, tid=tid, svc="ticket-status-service",
                 **{"kind": "SERVER", "links": list(links), "ticket.id": ticket, "ticket.state": state})]


class TestR15CheckTicket:
    def test_a_check_that_says_what_the_processing_says_passes(self):
        assert backoffice(worker_trace(t0=1500), check(t0=3000, state="completed")) == []
        assert backoffice(worker_trace(t0=1500), check(t0=1600, state="processing")) == []       # during the work (1500-1800)

    def test_a_check_with_the_wrong_state_fails(self):
        assert backoffice(worker_trace(t0=1500), check(t0=3000, state="queued")) == ["R15"]
        assert backoffice(worker_trace(t0=1500), check(t0=1200, state="completed")) == ["R15"]    # the work has not started

    def test_a_check_not_linked_to_the_queue_put_or_starting_before_it_fails(self):
        assert backoffice(worker_trace(), check(links=())) == ["R15"]
        assert backoffice(worker_trace(), check(t0=900, state="queued")) == ["R15"]               # the put ends at 970

    def test_a_check_that_puts_a_message_on_a_queue_fails(self):
        put = span(650, "publish orders", 3010, 3014, 601, tid=6, svc="ticket-status-service", kind="PRODUCER", **{"ticket.id": "TKT-1"})
        assert backoffice(worker_trace(), check(), [put]) == ["R15"]
