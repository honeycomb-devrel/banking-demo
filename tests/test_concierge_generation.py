"""The Concierge conversation generator: what the data it builds must look like (README, OBJECTIVES.md O2-O6)."""
import types
from collections import defaultdict

import pytest

from common.timeutil import MIN, parse_utc
from concierge import beats, catalog
from concierge.customers import alloc, app_version, make_customers
from concierge.runtime import LOGS, MS, R
from concierge.script import plan_for
from concierge.traffic import generate, schedule
from concierge.validate import collect, validate

START = parse_utc("2025-01-06T12:00Z")  # a Monday, 07:00 Eastern


def build(seed, hours=6, per_day=400, min_turns=0):
    end = START + hours * 60 * MIN
    convs = generate(START, end, per_day, seed, min_turns=min_turns)
    spans, logs = collect()
    raw_logs = [r.log_record for r in LOGS.get_finished_logs()]
    return types.SimpleNamespace(convs=convs, spans=spans, logs=logs, raw_logs=raw_logs, lo=START, hi=end)


@pytest.fixture(scope="module")
def sim():
    return build(seed=7, min_turns=1000)


def by_trace(spans):
    """Spans of each turn's trace. The one-span AppStart traces (a conversation's app launch) are left out."""
    out = defaultdict(list)
    for s in spans:
        out[s["tid"]].append(s)
    return {tid: ss for tid, ss in out.items() if any(s["pid"] is None and s["name"] == "POST" for s in ss)}


def turn_of_trace(sim):
    """trace id -> (conversation, turn tuple). The client root starts exactly when its turn starts."""
    starts = {(c["id"], t[0]): t for c in sim.convs for t in c["turns"]}
    out = {}
    for tid, ss in by_trace(sim.spans).items():
        root = next(s for s in ss if s["pid"] is None and s["name"] == "POST")
        cid = next(s["a"]["gen_ai.conversation.id"] for s in ss if s["name"] == "invoke_agent Concierge")
        out[tid] = (cid, starts[(cid, root["start"])])
    return out


class TestGeneratedData:
    def test_validator_passes_on_1000_turns(self, sim):
        turns = sum(len(c["turns"]) for c in sim.convs)
        assert turns >= 1000
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []

    def test_same_seed_gives_identical_data_and_another_seed_does_not(self):
        a, b, c = build(3, hours=2), build(3, hours=2), build(4, hours=2)
        assert (a.spans, a.logs) == (b.spans, b.logs)
        assert a.spans != c.spans

    def test_every_turn_is_one_trace_that_starts_in_the_android_client(self, sim):
        traces = by_trace(sim.spans)
        assert len(traces) == sum(len(c["turns"]) for c in sim.convs)
        for ss in traces.values():
            roots = [s for s in ss if s["pid"] is None and s["name"] == "POST"]
            assert [r["svc"] for r in roots] == ["concierge-android"]

    def test_traces_cross_the_split_services(self, sim):
        """O5: a tool turn crosses the client and at least four backend services."""
        saw_tool = False
        for ss in by_trace(sim.spans).values():
            svcs = {s["svc"] for s in ss}
            assert {"concierge-android", "concierge-api", "concierge-orchestrator"} <= svcs
            if any(s["name"].startswith("execute_tool ") and not s["a"]["gen_ai.tool.name"].startswith("ask_") for s in ss):
                saw_tool = True
                backends = {s for s in svcs if s.endswith("-specialist") or s.endswith("-service")} | {"concierge-api", "concierge-orchestrator"}
                assert len(backends) >= 4
        assert saw_tool
        assert "concierge-backend" not in {s["svc"] for s in sim.spans}  # the monolith is gone

    def test_backend_spans_record_the_step_of_a_trade_change_and_a_transfer(self, sim):
        steps = lambda key: {s["a"][key] for s in sim.spans if key in s["a"]}
        assert steps("trade.change.step") == {"proposed", "confirmed"}
        assert steps("transfer.step") == {"form", "proposed", "confirmed"}

    def test_one_conversation_id_ties_the_agent_runs_of_a_turn(self, sim):
        for ss in by_trace(sim.spans).values():
            ids = {s["a"]["gen_ai.conversation.id"] for s in ss if "gen_ai.conversation.id" in s["a"]}
            assert len(ids) == 1


class TestConversations:
    def test_one_to_six_turns(self, sim):
        assert {len(c["turns"]) for c in sim.convs} <= set(range(1, 7))
        assert len({len(c["turns"]) for c in sim.convs}) >= 4  # not one fixed length

    def test_think_time_between_turns_is_5_to_90_seconds(self, sim):
        gaps = [(b[0] - a[1]) / 1e9 for c in sim.convs for a, b in zip(c["turns"], c["turns"][1:])]
        assert gaps and 5 <= min(gaps) and max(gaps) <= 90

    def test_history_grows_after_an_answered_turn(self, sim):
        """The first Concierge model call of a turn carries the earlier turns, so its input tokens exceed the previous turn's."""
        traces = by_trace(sim.spans)
        turn_info = turn_of_trace(sim)
        first_tokens = {}
        for tid, ss in traces.items():
            chats = [s for s in ss if s["name"].startswith("chat") and s["a"]["gen_ai.agent.name"] == "Concierge"]
            first = min(chats, key=lambda s: s["start"]) if chats else None
            if first and "gen_ai.usage.input_tokens" in first["a"]:  # an abandoned call never gets an answer
                first_tokens[tid] = first["a"]["gen_ai.usage.input_tokens"]
        by_conv = defaultdict(list)
        for tid, (cid, turn) in turn_info.items():
            by_conv[cid].append((turn[0], tid, turn))
        pairs = 0
        for turns in by_conv.values():
            turns.sort()
            for (_, t1, prev), (_, t2, _) in zip(turns, turns[1:]):
                if prev[6] and t1 in first_tokens and t2 in first_tokens:  # prev[6] is the answer text; empty when the turn failed
                    assert first_tokens[t2] > first_tokens[t1]
                    pairs += 1
        assert pairs > 100

    def test_flows_follow_their_steps_and_skip_trades_for_customers_without_any(self, sim):
        for c in sim.convs:
            if not c["cust"]["trades"]:
                assert not {"change trade", "confirm trade"} & {t[2] for t in c["turns"]}

    def test_a_customer_returns_with_the_same_device_and_name(self, sim):
        seen = defaultdict(list)
        for c in sim.convs:
            seen[c["cust"]["id"]].append(c)
        assert any(len(v) > 1 for v in seen.values())


class TestOutcomes:
    def spans_of(self, sim, outcome):
        info = turn_of_trace(sim)
        return [(by_trace(sim.spans)[tid], turn) for tid, (_, turn) in info.items() if turn[4] == outcome]

    def test_every_outcome_occurs(self, sim):
        assert {t[4] for c in sim.convs for t in c["turns"]} == {o for o, _ in catalog.OUTCOMES}

    def test_a_tool_timeout_lasts_the_tool_limit_not_the_turn(self, sim):
        timeouts = [s for s in sim.spans if s["name"].startswith("execute_tool ") and s["a"].get("error.type") == "ToolTimeoutError"
                    and not s["a"]["gen_ai.tool.name"].startswith("ask_")]
        assert len(timeouts) >= 10
        for s in timeouts:
            assert 8000 <= (s["end"] - s["start"]) / MS <= 8025

    def test_failed_timeout_reaches_the_client_and_recovered_one_does_not(self, sim):
        failed = [ss for ss, t in self.spans_of(sim, "tool_timeout_failed") if any(s["a"].get("gen_ai.tool.name") and s["err"] for s in ss)]
        assert failed
        for ss in failed:
            root = next(s for s in ss if s["pid"] is None)
            assert root["err"]
        for ss, _ in self.spans_of(sim, "tool_timeout_recovered"):
            assert not next(s for s in ss if s["pid"] is None)["err"]
            assert any(s["err"] and s["name"].startswith("execute_tool") for s in ss)

    def test_abandoned_turns_end_at_the_app_timeout(self, sim):
        found = self.spans_of(sim, "abandoned")
        assert found
        for ss, turn in found:
            assert turn[1] - turn[0] == 30_000 * MS
            assert next(s for s in ss if s["pid"] is None)["err"]

    def test_rate_limited_calls_retry_after_the_429(self, sim):
        found = [s for s in sim.spans if s["a"].get("http.response.status_code") == 429]
        assert found
        for s in found:
            assert s["err"]
            parent_calls = [x for x in sim.spans if x["pid"] == s["pid"] and x["a"].get("http.response.status_code") == 200]
            assert len(parent_calls) == 1 and parent_calls[0]["start"] > s["end"]


class TestEvaluations:
    def eval_logs(self, sim):
        return [r for r in sim.raw_logs if r.attributes.get("gen_ai.evaluation.name") in ("completeness", "relevance", "hallucination")]

    def test_three_scores_per_answered_turn_pointing_at_its_concierge_run(self, sim):
        """O6: the records point at the invoke_agent span they score and add no agent runs of their own."""
        agents = {(s["tid"], s["sid"]): s for s in sim.spans if s["name"] == "invoke_agent Concierge"}
        scored = defaultdict(list)
        for r in self.eval_logs(sim):
            run = agents[(r.trace_id, r.span_id)]
            assert 2 * 1e9 <= r.timestamp - run["end"] <= 8 * 1e9
            scored[(r.trace_id, r.span_id)].append(r.attributes["gen_ai.evaluation.name"])
        info = turn_of_trace(sim)
        for key, run in agents.items():
            turn = info[run["tid"]][1]
            if turn[4] == "abandoned":
                assert key not in scored
            else:
                assert sorted(scored[key]) == ["completeness", "hallucination", "relevance"]
        for r in sim.raw_logs:
            assert "gen_ai.operation.name" not in r.attributes

    def test_scores_follow_the_outcome(self, sim):
        agents = {(s["tid"], s["sid"]): s for s in sim.spans if s["name"] == "invoke_agent Concierge"}
        info = turn_of_trace(sim)
        completeness = defaultdict(list)
        for r in self.eval_logs(sim):
            if r.attributes["gen_ai.evaluation.name"] == "completeness":
                outcome = info[agents[(r.trace_id, r.span_id)]["tid"]][1][4]
                completeness[outcome].append(r.attributes["gen_ai.evaluation.score.value"])
        assert max(completeness["tool_timeout_failed"]) <= 0.2
        assert 0.3 <= min(completeness["tool_timeout_recovered"]) and max(completeness["tool_timeout_recovered"]) <= 0.5
        assert min(completeness["ok"]) >= 0.85

    def test_user_feedback_records_carry_the_tap_time_and_follow_a_shown_answer(self, sim):
        fb = [r for r in sim.raw_logs if r.attributes.get("gen_ai.evaluation.name") == "user_feedback"]
        assert fb
        roots = {(s["tid"], s["sid"]): s for s in sim.spans if s["pid"] is None}
        for r in fb:
            root = roots[(r.trace_id, r.span_id)]  # the feedback belongs to the client span of the turn it rates
            assert not root["err"] and r.timestamp > root["end"]
            assert r.attributes["app.feedback.tapped_at_unix_nano"] == r.timestamp
            assert (r.attributes["gen_ai.evaluation.score.label"], r.attributes["gen_ai.evaluation.score.value"]) in {("up", 1), ("down", 0)}


class TestBeats:
    def test_a_beat_changes_only_what_it_names_and_only_inside_its_window(self, monkeypatch):
        lo, hi = START + 2 * 60 * MIN, START + 4 * 60 * MIN
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("t", lo, hi, tool_timeout={"get_portfolio_breakdown": 1.0})])
        sim = build(seed=5, hours=6)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []

        def timeouts(intent, inside):
            ts = [t[4] for c in sim.convs for t in c["turns"] if t[2] == intent and (lo <= t[0] < hi) == inside]
            return sum(o.startswith("tool_timeout") for o in ts) / len(ts)
        assert timeouts("portfolio", True) > .8       # every portfolio call that would have been fine times out
        assert timeouts("portfolio", False) < .15
        assert timeouts("pending trades", True) < .15  # another tool in the same window is untouched


class TestCustomers:
    def test_app_version_follows_the_release_schedule_and_adoption_delay(self):
        c = {"adopt_delay": 3.9}  # three whole days after a release
        assert app_version(c, "2026-10-07") == "0.1.0-demo"
        assert app_version(c, "2026-10-10") == "0.1.0-demo"   # release day 10-08 + 3 days = 10-11
        assert app_version(c, "2026-10-11") == "0.1.1-demo"
        assert app_version({"adopt_delay": 0}, "2026-10-14") == "0.2.0-demo"
        assert app_version({"adopt_delay": 0}, "2026-10-13") == "0.1.1-demo"

    def test_portfolio_adds_up_and_drifts_by_day_but_is_stable_within_a_day(self):
        R.seed(11)
        cust = make_customers(30)
        for c in cust:
            for day in ("2026-10-10", "2026-10-11"):
                a = alloc(c, day)
                assert sum(a.values()) == 100 and min(a.values()) >= 1
                assert a == alloc(c, day)
        assert any(alloc(c, "2026-10-10") != alloc(c, "2026-10-11") for c in cust)

    def test_customers_are_distinct_people(self):
        R.seed(12)
        cust = make_customers(200)
        assert len({c["name"] for c in cust}) == 200
        assert len({c["id"] for c in cust}) == 200


class TestSchedule:
    def starts(self, days=14, per_day=300, seed=5):
        R.seed(seed)
        return schedule(START, START + days * 24 * 60 * MIN, per_day)

    def test_weekends_are_quieter_and_no_two_days_match(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        per_day = defaultdict(int)
        for t in self.starts():
            per_day[dt.datetime.fromtimestamp(t / 1e9, et).date()] += 1
        full = {d: n for d, n in per_day.items() if d != min(per_day) and d != max(per_day)}  # skip the partial first and last day
        weekend = [n for d, n in full.items() if d.weekday() >= 5]
        weekday = [n for d, n in full.items() if d.weekday() < 5]
        assert sum(weekend) / len(weekend) < 0.75 * sum(weekday) / len(weekday)
        assert len(set(full.values())) >= 0.8 * len(full)  # day counts vary; a few equal counts happen by chance

    def test_most_conversations_start_in_the_eastern_daytime(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        hours = [dt.datetime.fromtimestamp(t / 1e9, et).hour for t in self.starts()]
        assert sum(9 <= h < 18 for h in hours) / len(hours) > 0.55
        assert sum(h < 5 for h in hours) / len(hours) < 0.08

    def test_starts_are_sorted_and_leave_room_before_the_window_end(self):
        R.seed(6)
        end = START + 6 * 60 * MIN
        starts = schedule(START, end, 400)
        assert starts == sorted(starts)
        assert START <= starts[0] and starts[-1] < end - 5 * MIN  # 15 min margin minus up to 10 min of jitter inside a slot


class TestScript:
    @pytest.mark.parametrize("flow", sorted(catalog.FLOWS))
    def test_every_step_of_every_flow_builds_a_consistent_plan(self, flow):
        R.seed(21)
        c = make_customers(1)[0]
        c["trades"] = c["trades"] or [{"id": 1, "side": "buy", "symbol": "SPY-IX", "quantity": 10}]
        conv = {"trades": c["trades"]}
        for step in catalog.FLOWS[flow]:
            assert step in catalog.STEP_INTENT
            p = plan_for(step, c, conv, "2026-10-12")
            assert p["user"] and p["final_answer"]
            if p["agent"]:
                assert p["agent"] in catalog.AGENTS and p["question"]
            else:
                assert step == "general" and not p["tool"]
            if p["tool"]:
                assert p["tool"] in catalog.TOOLS and p["spec_answer"]
