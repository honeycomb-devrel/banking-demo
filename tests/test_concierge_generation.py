"""The Concierge conversation generator: what the data it builds must look like (README, OBJECTIVES.md O2-O6)."""
import json, statistics, types
from collections import Counter, defaultdict

import pytest

from common.timeutil import MIN, parse_utc
from concierge import beats, catalog, processes
from concierge.conversation import APPLIED_OUTCOMES, build_conv
from concierge.customers import MAX_CUSTOMERS, alloc, app_version, default_customers, holdings, make_customers
from concierge.runtime import LOGS, MS, R, SPANS
from concierge.script import plan_for
from concierge.traffic import TooFewCustomers, generate, schedule
from concierge.validate import collect, validate

START = parse_utc("2025-01-06T12:00Z")  # a Monday, 07:00 Eastern


def build(seed, hours=6, per_day=400, min_turns=0):
    end = START + hours * 60 * MIN
    convs = generate(START, end, per_day, seed, min_turns=min_turns)
    spans, logs = collect()
    raw_logs = [r.log_record for r in LOGS.get_finished_logs()]
    exceptions = defaultdict(int)  # (trace id, span id) -> number of exception events
    stacktraces = {}  # (trace id, span id) -> the exception.stacktrace of each exception event
    for s in SPANS.get_finished_spans():
        ctx = s.get_span_context()
        exceptions[(ctx.trace_id, ctx.span_id)] = sum(e.name == "exception" for e in s.events)
        stacktraces[(ctx.trace_id, ctx.span_id)] = [e.attributes.get("exception.stacktrace") for e in s.events if e.name == "exception"]
    return types.SimpleNamespace(convs=convs, spans=spans, logs=logs, raw_logs=raw_logs, exceptions=exceptions, stacktraces=stacktraces, lo=START, hi=end)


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

    def test_only_agent_and_model_spans_carry_the_conversation_id(self, sim):
        names = {"chat": set(), "invoke_agent": set(), "execute_tool": set(), "execute_event_loop_cycle": set()}
        for s in sim.spans:
            kind = s["name"].split(" ")[0]
            has = "gen_ai.conversation.id" in s["a"]
            if kind in names:
                assert has, s["name"]  # every agent, model and tool-call span has it
            else:
                assert not has, f"{s['svc']} {s['name']} must not carry gen_ai.conversation.id"  # POST /chat, POST, auth, session, request.validate, DB, tool backends
        assert {s["name"] for s in sim.spans if "POST /chat" == s["name"]}  # the API span exists and was checked
        for r in sim.raw_logs:
            if r.attributes.get("gen_ai.evaluation.name") in ("completeness", "relevance", "hallucination", "user_feedback"):
                assert "gen_ai.conversation.id" in r.attributes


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

    def test_the_api_server_span_has_a_response_status_that_matches_the_outcome(self, sim):
        info = turn_of_trace(sim)
        seen = set()
        for tid, ss in by_trace(sim.spans).items():
            (api,) = [s for s in ss if s["name"] == "POST /chat"]
            outcome = info[tid][1][4]
            assert api["a"]["http.response.status_code"] == (499 if outcome == "abandoned" else 200)
            seen.add(outcome)
        assert "abandoned" in seen and "ok" in seen

    def test_a_429_outcome_always_shows_its_429_and_no_other_turn_does(self, sim):
        n429 = sum(s["a"].get("http.response.status_code") == 429 for s in sim.spans)
        assert n429 == sum(t[4] == "provider_429_retry" for c in sim.convs for t in c["turns"]) > 5

    def test_every_outcome_occurs(self, sim):
        assert {t[4] for c in sim.convs for t in c["turns"]} == {o for o, _ in catalog.OUTCOMES} | {catalog.RUNAWAY_OUTCOME}

    def test_a_tool_timeout_lasts_the_tool_limit_not_the_turn(self, sim):
        timeouts = [s for s in sim.spans if s["name"].startswith("execute_tool ") and s["a"].get("error.type") == "ToolTimeoutError"
                    and not s["a"]["gen_ai.tool.name"].startswith("ask_")]
        assert len(timeouts) >= 10
        for s in timeouts:
            assert 8000 <= (s["end"] - s["start"]) / MS <= 8025

    def test_a_timeout_is_one_error_chain_from_the_tool_down_and_the_agents_still_answer(self, sim):
        """Tool span, its HTTP call and the backend SERVER span (499) carry the error and one exception event each; no agent, cycle, chat, API
        span or client root does. Both agents and the client get an answer."""
        found = self.spans_of(sim, "tool_timeout_recovered")
        assert found
        for ss, turn in found:
            by = {s["sid"]: s for s in ss}
            erred = [s for s in ss if s["err"]]
            tool = next(s for s in erred if s["name"].startswith("execute_tool"))
            http = next(s for s in ss if s["pid"] == tool["sid"])
            srv = next(s for s in ss if s["pid"] == http["sid"])
            assert {s["sid"] for s in erred} == {tool["sid"], http["sid"], srv["sid"]}   # one chain: tool -> HTTP call -> backend
            assert srv["a"]["http.response.status_code"] == 499 and srv["a"]["error.type"] == "ClientClosedRequest"
            assert all(sim.exceptions[(s["tid"], s["sid"])] == 1 for s in erred)
            assert sum(sim.exceptions[(s["tid"], s["sid"])] for s in ss) == 3
            assert not next(s for s in ss if s["pid"] is None)["err"]
            agents = [s for s in ss if s["name"].startswith("invoke_agent")]
            assert len(agents) == 2 and all("gen_ai.output.messages" in s["a"] for s in agents)
            assert turn[6]   # the client shows an answer

    def test_only_the_database_query_of_a_timeout_outlives_its_parent(self, sim):
        """The tool is cancelled at 8 s, the query has no statement timeout and ends 2-5 minutes in, untagged by conversation, not as an error."""
        found = self.spans_of(sim, "tool_timeout_recovered")
        assert found
        for ss, _ in found:
            by = {s["sid"]: s for s in ss}
            late = [s for s in ss if s["pid"] in by and s["end"] > by[s["pid"]]["end"]]
            assert len(late) == 1
            db = late[0]
            assert db["a"]["app.outlived_cancelled_parent"] is True and db["a"]["db.system.name"] == "postgresql"
            assert not db["err"] and "gen_ai.conversation.id" not in db["a"]
            assert 120 <= (db["end"] - db["start"]) / MS / 1000 <= 300
            assert db["end"] > next(s for s in ss if s["pid"] is None)["end"]
            assert sum("app.outlived_cancelled_parent" in s["a"] for s in ss) == 1
        for s in sim.spans:   # no other span of any outcome carries the tag
            assert ("app.outlived_cancelled_parent" in s["a"]) == (s["a"].get("db.system.name") is not None and s["end"] - s["start"] > 100_000 * MS)

    def test_abandoned_turns_are_a_user_cancel_at_a_random_time_and_the_server_ends_after_the_client(self, sim):
        found = self.spans_of(sim, "abandoned")
        assert len(found) >= 5
        lengths = set()
        for ss, turn in found:
            lo, hi = catalog.ABANDON_MS
            assert lo * MS <= turn[1] - turn[0] <= hi * MS < catalog.APP_TIMEOUT_MS * MS
            lengths.add(turn[1] - turn[0])
            root = next(s for s in ss if s["pid"] is None)
            assert root["err"] and root["a"]["error.type"] == "java.io.IOException" and root["end"] == turn[1]
            api, conc = (next(s for s in ss if s["name"] == n) for n in ("POST /chat", "invoke_agent Concierge"))
            hung = next(s for s in ss if s["name"].startswith("chat ") and s["pid"] != conc["sid"] and s["a"]["gen_ai.agent.name"] == "Concierge")
            assert (hung["a"]["error.type"], conc["a"]["error.type"]) == ("AbortError", "CancelledError")
            assert hung["end"] <= conc["end"] <= api["end"]
            assert 20 * MS <= hung["end"] - root["end"] and api["end"] - root["end"] <= 200 * MS
            assert {s["a"]["app.scenario"] for s in ss if "app.scenario" in s["a"]} == {"client_abandoned"}
        assert len(lengths) == len(found)  # no flat line of equal durations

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
            assert r.timestamp == run["end"]  # stamped at the end of the span it scores, so it shows on that span's timeline
            assert 2 * 1e9 <= r.attributes["evaluation.judged_at_unix_nano"] - run["end"] <= 8 * 1e9  # the real judge time
            assert r.severity_text == "INFO"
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
        assert 0.3 <= min(completeness["tool_timeout_recovered"]) and max(completeness["tool_timeout_recovered"]) <= 0.5
        assert min(completeness["ok"]) >= 0.85

    def test_user_feedback_is_stamped_at_the_end_of_the_client_span_and_keeps_the_tap_time(self, sim):
        fb = [r for r in sim.raw_logs if r.attributes.get("gen_ai.evaluation.name") == "user_feedback"]
        assert fb
        roots = {(s["tid"], s["sid"]): s for s in sim.spans if s["pid"] is None}
        for r in fb:
            root = roots[(r.trace_id, r.span_id)]  # the feedback belongs to the client span of the turn it rates
            assert not root["err"] and r.timestamp == root["end"]  # stamped at the end of the client span it rates
            assert 2e9 <= r.attributes["app.feedback.tapped_at_unix_nano"] - root["end"] <= 20e9  # the real tap time
            assert (r.attributes["gen_ai.evaluation.score.label"], r.attributes["gen_ai.evaluation.score.value"]) in {("up", 1), ("down", 0)}


class TestStorySchedule:
    """When the stories begin: random, varied, never tied to a date, and the same for every window that asks."""
    LO = parse_utc("2026-06-01T00:00Z")
    MONTH = 28 * beats.DAY

    def begins(self, name, seed, lo=None, days=28):
        lo = self.LO if lo is None else lo
        return beats.begins(name, seed, lo, lo + days * beats.DAY)

    def test_the_number_of_runs_and_the_gaps_between_them_vary_from_seed_to_seed(self):
        counts = {s: len(self.begins("rate-limit-afternoon", s)) for s in range(30)}
        assert len(set(counts.values())) >= 3 and min(counts.values()) < max(counts.values())          # 1-3 per week: 4 to 12 in 28 days
        gaps = {round(b - a) // beats.HOUR for s in range(30) for a, b in zip(self.begins("trades-service-slow", s), self.begins("trades-service-slow", s)[1:])}
        assert len(gaps) >= 10                                                                         # the space between repeats is not fixed

    def test_each_story_begins_in_its_own_hours_and_on_a_weekday_when_it_says_so(self):
        import datetime as dt
        for name, st in beats.STORIES.items():
            for seed in range(10):
                for t in self.begins(name, seed, days=56):
                    d = dt.datetime.fromtimestamp(t / 1e9, dt.timezone.utc)
                    if st.hours:
                        assert st.hours[0] <= d.hour + d.minute / 60 < st.hours[1], (name, d)
                    if st.weekdays:
                        assert d.weekday() < 5, (name, d)

    def test_stories_do_not_all_begin_at_once_and_never_overlap_themselves(self):
        for seed in range(30):
            every = sorted((t, n) for n in beats.STORIES for t in self.begins(n, seed, days=56))
            assert all(b[0] - a[0] >= beats.APART for a, b in zip(every, every[1:]) if a[1] != b[1]), seed
            for n in beats.STORIES:
                mine = self.begins(n, seed, days=56)
                assert all(b - a >= beats.length(n) * beats.HOUR for a, b in zip(mine, mine[1:])), (n, seed)

    def test_every_story_shows_up_over_a_couple_of_months(self):
        for n in beats.STORIES:
            assert sum(len(self.begins(n, s, days=56)) for s in range(20)) > 20, n

    def test_the_schedule_does_not_depend_on_the_window_asked_about(self):
        """A backfill sends a day at a time. Asking day by day finds the same begins as asking for the month, including a story that began
        the evening before and runs into the day."""
        for seed in (1, 2, 3):
            for n in beats.STORIES:
                whole = self.begins(n, seed)
                by_day = {t for d in range(28) for t in beats.begins(n, seed, self.LO + d * beats.DAY, self.LO + (d + 1) * beats.DAY)}
                assert {t for t in whole if t >= self.LO} <= by_day, (n, seed)
                for t in whole:   # every day a story touches knows about it
                    for d in range(28):
                        day_lo = self.LO + d * beats.DAY
                        if t < day_lo + beats.DAY and t + beats.length(n) * beats.HOUR > day_lo:
                            assert t in beats.begins(n, seed, day_lo, day_lo + beats.DAY), (n, seed, d)

    def test_a_story_that_began_before_the_window_is_in_it_while_it_runs(self):
        t = self.begins("app-hangs-on-send", 4, days=60)[0]       # 72 h long
        assert beats.begins("app-hangs-on-send", 4, t + 2 * beats.DAY, t + 3 * beats.DAY) == [t]
        assert beats.begins("app-hangs-on-send", 4, t + 3 * beats.DAY + 1, t + 4 * beats.DAY) == []   # over by then

    def test_a_chosen_time_is_used_as_given_and_an_unknown_name_is_refused(self):
        at = parse_utc("2031-02-03T04:05Z")
        assert beats.plan(["market-sell-off@2031-02-03T04:05Z"], 1, 0, 1) == [("market-sell-off", at)]
        assert [n for n, _ in beats.plan(None, 1, self.LO, self.LO + self.MONTH)] != []
        with pytest.raises(SystemExit, match="Unknown story"):
            beats.plan(["nope"], 1, 0, 1)

    @pytest.mark.parametrize("begin", ["2020-03-02T09:00Z", "2026-10-19T17:00Z", "2031-06-01T00:00Z"])
    def test_a_story_plays_from_any_start_with_the_same_offsets(self, begin):
        at = parse_utc(begin)
        beats.ACTIVE[:] = beats.play("portfolio-specialist-totals-bug", at)
        rate = lambda hours: beats.agent_bug(at + int(hours * 60 * MIN))
        assert rate(-0.01) == 0 and rate(0) == rate(10.99) == .1 and rate(11) == rate(34.99) == .05 and rate(35) == 0


class TestShowcase:
    """--showcase: every story once, one after another, the window sets the scale."""
    LO = parse_utc("2026-09-01T00:00Z")

    def plan(self, hours, seed=3, names=None):
        return beats.showcase(names or list(beats.STORIES), seed, self.LO, self.LO + int(hours * beats.HOUR))

    @pytest.mark.parametrize("hours", [1, 6, 24, 168, 1000])
    def test_every_story_plays_once_inside_the_window_and_never_overlaps_another(self, hours):
        plays = self.plan(hours)
        assert sorted(n for n, _, _ in plays) == sorted(beats.STORIES)
        end = self.LO + int(hours * beats.HOUR)
        for (n, t, k), (n2, t2, _) in zip(plays, plays[1:]):
            assert t + beats.length(n) * k * beats.HOUR <= t2 + 1, (n, n2)
        n, t, k = plays[-1]
        assert self.LO <= plays[0][1] and t + beats.length(n) * k * beats.HOUR <= end + 1

    def test_a_longer_window_gives_every_story_a_longer_arc_up_to_its_real_length(self):
        def scale(hours): return {n: beats.length(n) * k for n, _, k in self.plan(hours)}
        capped = lambda n: min(beats.length(n), beats.SHOWCASE_CAP_H)
        short, day, week, huge = scale(1), scale(24), scale(168), scale(1000)
        assert all(short[n] < day[n] < week[n] for n in short if short[n] > 2 / 60 + 1e-9)    # an arc grows with the window
        assert all(abs(huge[n] - capped(n)) < 1e-6 for n in huge)                           # at most the real length, and a long story at most the cap: 1000 h do not stretch a story
        assert all(abs(day[n] / day["market-sell-off"] - capped(n) / 3) < 1e-6 for n in day if day[n] > 2 / 60 + 1e-9 and day["market-sell-off"] > 2 / 60)   # one factor, same ratios of the capped lengths

    def test_a_long_story_takes_the_room_of_the_cap_so_the_short_ones_get_more(self):
        six = {n: beats.length(n) * k * 60 for n, _, k in self.plan(6)}              # minutes
        assert six["app-hangs-on-send"] == pytest.approx(six["prompt-change-lowers-quality"]) == pytest.approx(six["portfolio-specialist-totals-bug"])   # three capped stories
        assert six["app-hangs-on-send"] / six["payday-sweep-burst"] == pytest.approx(beats.SHOWCASE_CAP_H / .5)
        assert six["payday-sweep-burst"] > 2.2                                      # a 30 min story in 6 h is above the 2 minute floor (uncapped, it would be squeezed down to the floor)

    def test_no_story_is_shorter_than_the_floor_and_the_two_phases_keep_their_proportions(self):
        for n, t, k in self.plan(1):
            assert beats.length(n) * k * 60 >= 2 - 1e-9
        play = beats.play("portfolio-specialist-totals-bug", 0, stretch=.01)
        assert (play[1].start - play[0].start) / (play[0].end - play[0].start) == pytest.approx(1)      # phase two begins where phase one ends
        assert (play[1].end - play[1].start) / (play[0].end - play[0].start) == pytest.approx(24 / 11, rel=1e-3)

    def test_the_seed_decides_the_order_and_the_gaps_and_a_named_subset_is_enough(self):
        a, b = self.plan(6, seed=1), self.plan(6, seed=2)
        assert [n for n, _, _ in a] != [n for n, _, _ in b] and [t for _, t, _ in a] != [t for _, t, _ in b]
        assert self.plan(6, seed=1) == a
        assert [n for n, _, _ in self.plan(6, names=["market-sell-off", "app-hangs-on-send"])] in (["market-sell-off", "app-hangs-on-send"], ["app-hangs-on-send", "market-sell-off"])

    DAY = 24 * beats.HOUR - 20 * MIN       # the usable part of a 24 h window (traffic.usable_end)
    SHORT = ["rate-limit-afternoon", "trades-service-slow", "market-sell-off", "busy-rebalance-morning", "portfolio-service-timeouts"]   # 4 + 2.5 + 3 + 3 + 7 = 19.5 h
    LONG = ["app-hangs-on-send", "prompt-change-lowers-quality", "portfolio-specialist-totals-bug"]                                  # 72 h, 48 h, 35 h

    def real(self, names, seed=3, window=None):
        window = window or self.DAY
        return beats.showcase(names, seed, self.LO, self.LO + window, real_up_to_h=7), window

    def test_with_a_real_length_limit_the_short_stories_play_at_real_length_and_the_long_three_share_the_rest_with_one_factor(self):
        plays, window = self.real(self.SHORT + self.LONG)
        k = {n: f for n, _, f in plays}
        assert all(k[n] == 1.0 for n in self.SHORT)                                                    # 19.5 h of the day at real length
        assert 0 < k["app-hangs-on-send"] < 1 and len({round(k[n], 9) for n in self.LONG}) == 1         # one common factor below 1, so 72 : 48 : 35 stays
        used = sum(beats.length(n) * f for n, _, f in plays) * beats.HOUR
        assert used == pytest.approx(window)                                                             # the long three get all of the rest of the day
        for (n, t, f), (_, t2, _) in zip(plays, plays[1:]):
            assert t + beats.length(n) * f * beats.HOUR <= t2 + 1000                                    # one after another, nothing stacked (float ns)
        n, t, f = plays[-1]
        assert plays[0][1] == self.LO and t + beats.length(n) * f * beats.HOUR <= self.LO + window + 1000

    def test_when_the_short_stories_do_not_fit_they_share_one_factor_and_the_long_ones_get_a_sixth_of_the_window(self):
        plays, window = self.real(list(beats.STORIES))                                                  # all 13 stories: the short ones alone are 33.5 h
        short = {n: f for n, _, f in plays if beats.length(n) <= 7}
        long_ = {n: f for n, _, f in plays if beats.length(n) > 7}
        assert len(short) == 10 and len({round(f, 9) for f in short.values()}) == 1 and max(short.values()) < 1
        assert sum(beats.length(n) * f for n, f in long_.items()) * beats.HOUR == pytest.approx(beats.SHOWCASE_LONG_SHARE * window)
        assert sum(beats.length(n) * f for n, _, f in plays) * beats.HOUR == pytest.approx(window)
        with pytest.raises(ValueError, match="too short"):
            self.real(list(beats.STORIES), window=10 * MIN)

    def test_without_a_limit_nothing_changes(self):
        assert beats.showcase(self.SHORT + self.LONG, 3, self.LO, self.LO + self.DAY) == beats.showcase(self.SHORT + self.LONG, 3, self.LO, self.LO + self.DAY, real_up_to_h=None)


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
        assert timeouts("pending trades", True) < .3   # another tool in the same window is untouched


    def test_an_agent_bug_is_one_error_in_the_specialists_cycle_and_both_agents_answer(self, monkeypatch):
        lo, hi = START + 2 * 60 * MIN, START + 4 * 60 * MIN
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("t", lo, hi, agent_bug=1.0)])
        sim = build(seed=5, hours=6)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []
        turns = {tid: t for tid, (_, t) in turn_of_trace(sim).items()}
        bugs = [(tid, t) for tid, t in turns.items() if t[4] == "agent_bug"]
        assert bugs and all(lo <= t[0] < hi and t[2] == "portfolio" for _, t in bugs)   # only portfolio turns, only inside the window
        assert not [t for t in turns.values() if t[4] == "agent_bug" and not lo <= t[0] < hi]
        agents = {(s["tid"], s["sid"]): s for s in sim.spans if s["name"] == "invoke_agent Concierge"}
        scores = defaultdict(dict)
        for r in LOGS.get_finished_logs():
            a = r.log_record.attributes
            if a.get("gen_ai.evaluation.name") in ("completeness", "relevance", "hallucination") and "gen_ai.operation.name" not in a:
                scores[(r.log_record.trace_id, r.log_record.span_id)][a["gen_ai.evaluation.name"]] = a["gen_ai.evaluation.score.value"]
        for tid, turn in bugs:
            ss = by_trace(sim.spans)[tid]
            erred = [s for s in ss if s["err"]]
            assert len(erred) == 1 and erred[0]["name"] == "execute_event_loop_cycle" and erred[0]["svc"] == "portfolio-specialist"   # recorded once, where it happened
            assert sim.exceptions[(tid, erred[0]["sid"])] == 1
            stack = sim.stacktraces[(tid, erred[0]["sid"])][0]
            assert stack.startswith(erred[0]["a"]["error.type"] + ":") and "\n    at " in stack
            tool = next(s for s in ss if s["name"] == "execute_tool get_portfolio_breakdown")
            assert not tool["err"] and tool["end"] <= erred[0]["end"]   # the bug is in the code after the tool returned
            for name in ("invoke_agent PortfolioSpecialist", "invoke_agent Concierge"):   # both agents answer, neither is in error
                assert "gen_ai.output.messages" in next(s for s in ss if s["name"] == name)["a"]
            assert {s["a"]["app.scenario"] for s in ss if "app.scenario" in s["a"]} == {"agent_bug"}
            assert not next(s for s in ss if s["pid"] is None)["err"] and turn[6]
            conc = next(s for s in ss if s["name"] == "invoke_agent Concierge")
            sc = scores[(tid, conc["sid"])]
            assert sc["completeness"] <= .2 and sc["hallucination"] == 1

    def test_a_run_without_a_story_never_has_an_agent_bug(self):
        assert "agent_bug" not in {o for o, _ in catalog.OUTCOMES}


@pytest.fixture(scope="module")
def story_sim():
    """Three plain days, no story beat (the normal traffic is light, to keep the run short). The runaway turns are part of every run."""
    return build(seed=10, hours=72, per_day=30)


class TestRunawayValuation:
    """Issue #2: a turn inside an ordinary conversation whose context grows with every tool call until the model call is over the limit."""

    def runs(self, sim):
        """(conversation, spans of the trace of its runaway turn) for each conversation that has one."""
        by_cid = {}
        for ss in by_trace(sim.spans).values():
            conc = next(s for s in ss if s["name"] == "invoke_agent Concierge")
            if conc["a"]["app.scenario"] == "context_overflow":
                by_cid[conc["a"]["gen_ai.conversation.id"]] = ss
        return [(c, by_cid[c["id"]]) for c in sim.convs if "runaway" in c]

    def test_runaway_turns_sit_inside_ordinary_conversations_at_different_positions(self, story_sim):
        runs = [c for c, _ in self.runs(story_sim)]
        assert len(runs) >= 15
        for c in runs:
            r = c["runaway"]
            assert c["turns"][r["turn"]][4] == catalog.RUNAWAY_OUTCOME and sum(t[4] == catalog.RUNAWAY_OUTCOME for t in c["turns"]) == 1
            assert (c["turns"][r["turn"]][0], c["turns"][r["turn"]][1]) == (r["start"], r["end"]) and len(c["turns"]) <= 6
        assert any(len(c["turns"]) > 1 for c in runs)                                  # other requests in the same conversation
        assert {c["runaway"]["turn"] for c in runs} >= {0, 1}                           # first, and later in the conversation
        assert any(c["runaway"]["turn"] < len(c["turns"]) - 1 for c in runs)           # the conversation goes on after the recovery

    def test_a_plain_run_has_them_and_a_beat_can_only_change_the_rate(self, story_sim, monkeypatch):
        assert self.runs(story_sim)                                               # no --story, no beat: still there
        assert catalog.RUNAWAY_OUTCOME not in {o for o, _ in catalog.OUTCOMES}    # not a random outcome: only the rate below starts them
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("off", START, START + 24 * 60 * MIN, runaway=(0, 0))])
        off = build(seed=9, hours=24, per_day=30)                                 # what --runaway 0-0 does
        assert not [c for c in off.convs if "runaway" in c or catalog.STEP_INTENT[catalog.RUNAWAY_FLOW] in {t[2] for t in c["turns"]}]

    def test_the_rate_is_5_to_8_a_day_at_any_time_and_no_story_beat_dates_it(self):
        """The runaway turns are not a dated story: a date past the last story beat, or long before the first, has the same rate."""
        for day in ("2020-01-01", "2025-01-06", "2026-08-20", "2026-10-21", "2026-10-27", "2031-06-01"):
            assert beats.runaway_per_day(parse_utc(f"{day}T12:00Z")) == (5, 8), day
        assert not any(kw.get("runaway") for st in beats.STORIES.values() for _, _, kw in st.parts)   # no story sets or dates the rate

    def test_the_whole_run_passes_the_validator(self, story_sim):
        assert validate(story_sim.spans, story_sim.logs, story_sim.lo, story_sim.hi) == []

    def test_five_to_eight_runaway_conversations_a_day_spread_over_the_day(self, story_sim):
        per_day = defaultdict(list)
        for c, _ in self.runs(story_sim):
            per_day[(c["runaway"]["start"] - START) // (24 * 60 * MIN)].append((c["runaway"]["start"] - START) / (60 * MIN) % 24)
        assert sorted(per_day) == [0, 1, 2]
        for hours in per_day.values():
            assert 5 <= len(hours) <= 8
            assert len({int(h // 4) for h in hours}) >= 3  # at least three of the six 4-hour slots, not one cluster

    def specialist_chats(self, ss):
        return sorted((s for s in ss if s["name"].startswith("chat") and s["a"]["gen_ai.agent.name"] == "PortfolioSpecialist"), key=lambda s: s["start"])

    def test_input_tokens_grow_on_every_call_and_the_last_one_is_over_the_limit(self, story_sim):
        for c, ss in self.runs(story_sim):
            chats = self.specialist_chats(ss)
            tokens = [s["a"]["gen_ai.usage.input_tokens"] for s in chats]
            assert tokens == c["runaway"]["input_tokens"] and len(tokens) >= 4
            assert all(a < b for a, b in zip(tokens, tokens[1:]))
            assert max(tokens[:-1]) <= catalog.CONTEXT_LIMIT_TOKENS < tokens[-1]
            assert chats[-1]["err"] and not any(s["err"] for s in chats[:-1])

    def test_each_model_call_asks_for_ten_tools_that_run_before_the_next_call(self, story_sim):
        for c, ss in self.runs(story_sim):
            chats = self.specialist_chats(ss)
            tools = sorted((s for s in ss if s["a"].get("gen_ai.tool.name") in ("list_assets", "get_asset_valuation")), key=lambda s: s["start"])
            asked = [len([p for p in json.loads(s["a"]["gen_ai.output.messages"])[0]["parts"] if p["type"] == "tool_call"]) for s in chats[:-1]]
            assert asked[0] == 1 and set(asked[1:-1]) == {catalog.RUNAWAY_BATCH}  # the listing first, then ten at a time (the last batch may be shorter)
            assert 1 <= asked[-1] <= catalog.RUNAWAY_BATCH and len(tools) == sum(asked) == c["runaway"]["tool_calls"]
            at = 0
            for chat, nxt, n in zip(chats, chats[1:], asked):
                batch = tools[at:at + n]; at += n
                assert all(chat["end"] <= t["start"] and t["end"] <= nxt["start"] for t in batch)
                assert max(t["start"] for t in batch) < min(t["end"] for t in batch)  # side by side, not one after the other
                assert len({t["a"]["gen_ai.tool.call.id"] for t in batch}) == n

    def test_the_specialist_fails_and_the_concierge_recovers_with_an_answer(self, story_sim):
        for c, ss in self.runs(story_sim):
            erred = {s["name"]: s["a"]["error.type"] for s in ss if s["err"] and "error.type" in s["a"]}
            assert {n for n, t in erred.items() if t == catalog.OVERFLOW_ERROR} == {
                "invoke_agent PortfolioSpecialist", "execute_tool ask_portfolio_specialist", f"chat {catalog.MODEL}", "execute_event_loop_cycle"}
            assert sum(s["name"] == "execute_event_loop_cycle" and s["err"] for s in ss) == 1   # only the specialist's last cycle; the Concierge's cycles are fine
            assert [s["name"] for s in ss if s["err"]].count("POST") == 1 and set(erred.values()) == {catalog.OVERFLOW_ERROR, "400"}  # only the provider's HTTP 400 besides
            assert not any(s["a"].get("error.type") == "ToolTimeoutError" for s in ss)
            assert "gen_ai.output.messages" in next(s for s in ss if s["name"] == "invoke_agent PortfolioSpecialist")["a"]   # it fails, and says so
            assert c["turns"][c["runaway"]["turn"]][4] == catalog.RUNAWAY_OUTCOME and all(s["a"]["app.scenario"] == "context_overflow" for s in ss if "app.scenario" in s["a"])
            # the Concierge, the API and the app do not fail: the Concierge has an answer, made after the ask_ tool ended
            conc = next(s for s in ss if s["name"] == "invoke_agent Concierge")
            ask = next(s for s in ss if s["name"] == "execute_tool ask_portfolio_specialist")
            final = max((s for s in ss if s["name"].startswith("chat") and s["a"]["gen_ai.agent.name"] == "Concierge"), key=lambda s: s["start"])
            assert not conc["err"] and final["start"] >= ask["end"] and not final["err"]
            answer = json.loads(conc["a"]["gen_ai.output.messages"])[0]["parts"][0]["content"]
            assert answer and answer == c["turns"][c["runaway"]["turn"]][6] and "ContextWindowExceededError" in json.loads(final["a"]["gen_ai.input.messages"])[-1]["parts"][0]["response"]
            root = next(s for s in ss if s["pid"] is None)
            assert not root["err"] and root["a"]["http.response.status_code"] == 200 and not next(s for s in ss if s["name"] == "POST /chat")["err"]

    def test_the_recovered_turn_scores_low_on_completeness(self, story_sim):
        agents = {(s["tid"], s["sid"]): s for s in story_sim.spans if s["name"] == "invoke_agent Concierge"}
        runaway_tids = {ss[0]["tid"] for _, ss in self.runs(story_sim)}
        scores = [r.attributes["gen_ai.evaluation.score.value"] for r in story_sim.raw_logs if r.attributes.get("gen_ai.evaluation.name") == "completeness"
                  and agents[(r.trace_id, r.span_id)]["tid"] in runaway_tids]
        assert len(scores) == len(runaway_tids) and all(.1 <= x <= .3 for x in scores)

    def test_every_chat_span_can_be_priced_and_no_other_span_carries_cost(self, story_sim):
        for _, ss in self.runs(story_sim):
            for s in ss:
                if s["a"].get("gen_ai.operation.name") == "chat":
                    for key in ("gen_ai.response.model", "gen_ai.provider.name", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"):
                        assert s["a"].get(key) is not None, (s["name"], key)
                    assert len(s["a"]["gen_ai.input.messages"].encode()) <= catalog.MAX_ATTR_CHARS  # Honeycomb rejects a string field over 64 KB
                else:
                    assert not any(k.startswith("io.honeycomb.gen_ai.cost") for k in s["a"])

    def test_asset_count_is_100_to_200_comes_from_the_listing_and_varies(self, story_sim):
        counts = set()
        for c, ss in self.runs(story_sim):
            listing = next(s for s in ss if s["a"].get("gen_ai.tool.name") == "list_assets")
            n = len(json.loads(listing["a"]["gen_ai.tool.call.result"])["assets"])
            assert n == c["runaway"]["assets"] and 100 <= n <= 200
            valued = [json.loads(s["a"]["gen_ai.tool.call.arguments"])["asset_id"] for s in ss if s["a"].get("gen_ai.tool.name") == "get_asset_valuation"]
            assert len(valued) == len(set(valued)) == c["runaway"]["tool_calls"] - 1  # one tool call is the listing
            counts.add(n)
        assert len(counts) > 5

    def test_chat_spans_count_the_whole_history_and_record_its_newest_part(self, story_sim):
        """Rebuild the history of call n from the earlier calls' requests and their tool results, then check tokens and what is recorded."""
        strip = lambda m: {k: v for k, v in m.items() if k != "finish_reason"}
        dump = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))
        saw_truncation = False
        for _, ss in self.runs(story_sim):
            chats = self.specialist_chats(ss)
            results = {s["a"]["gen_ai.tool.call.id"]: s["a"]["gen_ai.tool.call.result"] for s in ss if "gen_ai.tool.call.result" in s["a"] and s["a"].get("gen_ai.tool.call.id")}
            full = json.loads(chats[0]["a"]["gen_ai.input.messages"])   # call 1: just the prompt
            assert len(full) == 1 and full[0]["role"] == "user"
            for n, chat in enumerate(chats):
                if n:
                    request = strip(json.loads(chats[n - 1]["a"]["gen_ai.output.messages"])[0])
                    full += [request] + [{"role": "tool", "parts": [{"type": "tool_call_response", "id": p["id"], "response": results[p["id"]]}]} for p in request["parts"]]
                assert chat["a"]["gen_ai.usage.input_tokens"] == 620 + len(dump(full)) // 4         # the tokens are those of the whole history
                shown = json.loads(chat["a"]["gen_ai.input.messages"])
                if shown == full:
                    continue
                saw_truncation = True
                dropped = int(shown[0]["parts"][0]["content"].split("truncated ")[1].split(" ")[0])  # "[instrumentation truncated N earlier messages]"
                assert shown[0]["role"] == "system" and shown[1:] == full[dropped:]                   # the newest messages, whole
                assert len(chat["a"]["gen_ai.input.messages"]) <= catalog.MAX_RECORDED_CHARS + 200
            tokens = [c["a"]["gen_ai.usage.input_tokens"] for c in chats]
            assert tokens[-1] > catalog.CONTEXT_LIMIT_TOKENS >= tokens[-2] and sum(tokens) > 300_000   # hundreds of thousands of tokens in one conversation
        assert saw_truncation

    def test_every_agent_run_has_a_system_prompt_input_and_output_and_runs_in_event_loop_cycles(self, sim):
        by_id = {(s["tid"], s["sid"]): s for s in sim.spans}
        kids = defaultdict(list)
        for s in sim.spans:
            if s["pid"] is not None:
                kids[(s["tid"], s["pid"])].append(s)
        for s in sim.spans:
            op = s["a"].get("gen_ai.operation.name")
            if s["name"].startswith("invoke_agent"):
                assert s["a"]["gen_ai.system_instructions"] and s["a"]["gen_ai.input.messages"]
                assert "gen_ai.output.messages" in s["a"] or s["a"]["app.scenario"] == "client_abandoned"   # only the client hang-up has no answer
                cycles = kids[(s["tid"], s["sid"])]
                assert cycles and {c["name"] for c in cycles} == {"execute_event_loop_cycle"}   # an agent's children are its cycles only
                assert s["a"]["agent.loop.cycles"] == len(cycles)
                assert s["a"]["agent.loop.tool_calls"] == sum(1 for c in cycles for k in kids[(c["tid"], c["sid"])] if k["name"].startswith("execute_tool"))
            elif op in ("chat", "execute_tool"):   # chat and tool spans of an agent sit in one of its cycles
                par = by_id[(s["tid"], s["pid"])]
                assert par["name"] == "execute_event_loop_cycle" and par["a"]["gen_ai.agent.name"] == s["a"]["gen_ai.agent.name"]
            elif s["name"] == "execute_event_loop_cycle":
                inner = kids[(s["tid"], s["sid"])]
                assert inner[0]["name"].startswith("chat") or any(k["name"].startswith("chat") for k in inner)
                assert s["end"] >= max(k["end"] for k in inner) and s["end"] - max(k["end"] for k in inner) <= 50 * MS

    def test_the_listing_takes_an_account_id_and_every_valuation_passes_it_with_the_asset_id(self, story_sim):
        for c, ss in self.runs(story_sim):
            tools = sorted((s for s in ss if s["a"].get("gen_ai.tool.name") in ("list_assets", "get_asset_valuation")), key=lambda s: s["start"])
            acct = json.loads(tools[0]["a"]["gen_ai.tool.call.arguments"])["account_id"]
            assert tools[0]["a"]["gen_ai.tool.name"] == "list_assets" and acct.startswith("ACC-")
            ask = next(s for s in ss if s["a"].get("gen_ai.tool.name") == "ask_portfolio_specialist")
            assert acct in json.loads(ask["a"]["gen_ai.tool.call.arguments"])["question"]  # the specialist got the account from the Concierge
            assets = {a["asset_id"] for a in json.loads(tools[0]["a"]["gen_ai.tool.call.result"])["assets"]}
            for s in tools[1:]:
                args = json.loads(s["a"]["gen_ai.tool.call.arguments"])
                assert set(args) == {"account_id", "asset_id"} and args["account_id"] == acct and args["asset_id"] in assets
                assert json.loads(s["a"]["gen_ai.tool.call.result"])["account_id"] == acct
        assert len({json.loads(next(s for s in ss if s["a"].get("gen_ai.tool.name") == "list_assets")["a"]["gen_ai.tool.call.arguments"])["account_id"]
                    for _, ss in self.runs(story_sim)}) > 5  # one account per customer

    def test_no_string_attribute_is_over_the_honeycomb_field_limit(self, story_sim):
        assert max(len(v.encode()) for s in story_sim.spans for v in s["a"].values() if isinstance(v, str)) <= catalog.MAX_ATTR_CHARS

    def test_ordinary_turns_stay_far_below_the_limit(self, sim):
        ordinary = [s for s in sim.spans if "gen_ai.usage.input_tokens" in s["a"] and s["a"].get("app.scenario") != catalog.RUNAWAY_OUTCOME]
        assert ordinary and max(s["a"]["gen_ai.usage.input_tokens"] for s in ordinary) < catalog.CONTEXT_LIMIT_TOKENS / 4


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

    def test_holdings_are_100_to_200_stable_by_symbol_and_drift_by_day(self):
        R.seed(13)
        cust = make_customers(20)
        for c in cust:
            a, b = holdings(c, "2026-10-10"), holdings(c, "2026-10-11")
            assert a == holdings(c, "2026-10-10")
            assert 100 <= len(a) <= 200 and 100 <= len(b) <= 200 and abs(len(a) - len(b)) <= 8
            assert len({h["symbol"] for h in a}) == len(a)
            k = min(len(a), len(b))
            assert [h["symbol"] for h in a[:k]] == [h["symbol"] for h in b[:k]]
            assert [h["price"] for h in a[:k]] != [h["price"] for h in b[:k]]
        assert len({len(holdings(c, "2026-10-10")) for c in cust}) > 5
        assert not set.intersection(*({h["symbol"] for h in holdings(c, "2026-10-10")} for c in cust[:3]))

    def test_customers_are_distinct_people(self):
        R.seed(12)
        cust = make_customers(200)
        assert len({c["name"] for c in cust}) == 200
        assert len({c["id"] for c in cust}) == 200

    def test_the_number_of_customers_is_limited_by_the_number_of_names(self):
        R.seed(14)
        assert MAX_CUSTOMERS >= 3000
        cust = make_customers(MAX_CUSTOMERS)
        assert len({c["name"] for c in cust}) == len({c["id"] for c in cust}) == MAX_CUSTOMERS   # every name and id is different even when the pool is full
        assert not any("moov" in c["name"].lower() for c in cust)
        with pytest.raises(ValueError, match=f"only {MAX_CUSTOMERS} different names"):
            make_customers(MAX_CUSTOMERS + 1)

    def test_the_same_seed_and_count_give_the_same_people(self):
        pools = []
        for seed, n in [(5, 400), (5, 400), (6, 400), (5, 401)]:
            R.seed(seed)
            pools.append(make_customers(n))
        assert pools[0] == pools[1]
        assert pools[0] != pools[2] and pools[0] != pools[3][:400]

    def test_the_default_number_of_customers_follows_the_volume(self):
        assert default_customers(150) == default_customers(0) == 300 and default_customers(5760) == 3840
        assert default_customers(10**9) == MAX_CUSTOMERS

    def test_a_day_of_5760_conversations_has_a_believable_spread_of_conversations_per_customer(self):
        """The default customers at 5,760 a day: nobody over the ceiling, nearly everyone at 5 or fewer, a median of 1-3, and the day passes the validator."""
        R.seed(1)
        start = parse_utc("2026-10-13T04:00Z")   # a Tuesday, midnight Eastern
        end = start + 24 * 60 * MIN + 20 * MIN   # the 20 min are room for the last conversations to finish
        convs = generate(start, end, 5760, 1, default_customers(5760))
        spans, logs = collect()
        assert validate(spans, logs, start, end) == []
        counts = sorted(Counter(c["cust"]["id"] for c in convs).values())
        assert len(convs) > 5000 and max(counts) <= 25
        assert sum(n <= 5 for n in counts) >= .95 * len(counts)
        assert sum(n > 5 for n in counts) <= .02 * len(counts) and 1 <= statistics.median(counts) <= 3

    def test_a_customer_at_the_ceiling_is_left_out_for_the_rest_of_the_day(self):
        R.seed(2)
        convs = generate(START, START + 12 * 60 * MIN, 400, 2, ncust=60, back_office=False, max_per_customer=7)   # 07:00-19:00 Eastern, one day
        counts = Counter(c["cust"]["id"] for c in convs)
        assert len(convs) > 200 and max(counts.values()) == 7 and sum(n == 7 for n in counts.values()) > 3   # the ceiling is reached, not passed

    def test_a_pool_too_small_for_the_day_is_refused(self):
        with pytest.raises(TooFewCustomers, match=r"Use at least \d+ customers"):
            generate(START, START + 6 * 60 * MIN, 1500, 3, ncust=30, max_per_customer=5, back_office=False)


    def test_a_confirmed_trade_change_shows_in_the_next_pending_trades_list(self):
        """A customer who only does trades: list, change, confirm, list again. The second list names the confirmed quantity."""
        cust = make_customers(1)[0]
        cust["trades"] = [{"id": 1, "side": "buy", "symbol": "ABC", "quantity": 20}]
        cust["pref"] = {k: (1 if k == "trades" else 1e-9) for k in catalog.START_FLOWS}
        checked = 0
        for seed in range(300):
            R.seed(seed)
            conv = build_conv(cust, START)
            intents = [t[2] for t in conv["turns"]]
            if intents != ["pending trades", "change trade", "confirm trade", "pending trades"] or not {conv["turns"][2][4], conv["turns"][3][4]} <= set(APPLIED_OUTCOMES):
                continue
            quantity = conv["change"][1]
            assert conv["trades"][0]["quantity"] == quantity and f"buy {quantity} ABC" in conv["turns"][3][6]
            checked += 1
        assert checked >= 3

    def test_no_customer_has_two_conversations_at_once(self):
        """A pool of 30 people for a busy day: the same person is drawn again within minutes, so a draw must skip people who are still in a conversation."""
        R.seed(3)
        convs = generate(START, START + 6 * 60 * MIN, 1500, 3, ncust=30, max_per_customer=10**6)
        by_cust = defaultdict(list)
        for c in convs:
            by_cust[c["cust"]["id"]].append((c["turns"][0][0], c["turns"][-1][1]))
        assert len(convs) > 100 and len(by_cust) == 30
        for spans in by_cust.values():
            spans.sort()
            assert all(a_end <= b_start for (_, a_end), (b_start, _) in zip(spans, spans[1:]))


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
        assert START <= starts[0] and starts[-1] < end - 20 * MIN  # 15 min for the conversation, 5 for a DB query that outlives a timeout

    def test_the_margin_also_holds_when_the_window_is_not_a_whole_number_of_slots(self):
        """A start is up to one 10 min slot after its slot's first minute; the last slot must still leave the full margin."""
        end = START + 6 * 60 * MIN + 5 * MIN
        for seed in range(30):
            R.seed(seed)
            assert max(schedule(START, end, 2000)) < end - 20 * MIN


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


@pytest.fixture(scope="module")
def bo_sim():
    """One day (07:00 Eastern to 07:00 the next day, so it holds market hours, the 20:00 settlement run and the 02:00-03:00 nightly runs)."""
    return build(seed=21, hours=24, per_day=250)


def bo_roots(spans):
    """The process traces of the back office: their root spans."""
    return [s for s in spans if s["pid"] is None and "bo.process" in s["a"]]


def spans_of(spans, root):
    return [s for s in spans if s["tid"] == root["tid"]]


class TestBackOffice:
    """Issue #35: the confirm tools hand their work to a queue and return a ticket; workers, nightly runs and the app's status requests are traces of their own."""

    def confirm_spans(self, sim):
        return [s for s in sim.spans if s["name"] in ("publish orders", "publish transfers.outbound") and s["kind"] == "PRODUCER" and "ticket.id" in s["a"]
                and s["svc"] in ("trades-service", "transfers-service", "portfolio-service")]

    def test_a_confirm_tool_that_worked_puts_a_message_on_a_queue_and_hands_out_a_ticket(self, bo_sim):
        puts = self.confirm_spans(bo_sim)
        assert len(puts) >= 20
        by_id = {(s["tid"], s["sid"]): s for s in bo_sim.spans}
        tools = {"trades-service": "apply_trade_change", "transfers-service": "apply_transfer", "portfolio-service": "apply_rebalance"}
        for p in puts:
            srv = by_id[(p["tid"], p["pid"])]                                   # the put is inside the tool backend's SERVER span, so R2 holds
            assert srv["kind"] == "SERVER" and srv["svc"] == p["svc"] and p["end"] <= srv["end"]
            tool = next(s for s in bo_sim.spans if s["tid"] == p["tid"] and s["name"] == f"execute_tool {tools[p['svc']]}")
            tid = p["a"]["ticket.id"]
            assert tid in tool["a"]["gen_ai.tool.call.result"] and srv["a"]["ticket.id"] == tid
            final = next(s for s in bo_sim.spans if s["tid"] == p["tid"] and s["name"] == "invoke_agent Concierge")
            assert tid in final["a"]["gen_ai.output.messages"]                   # the customer is told the ticket, not the result
        assert {p["a"]["messaging.destination.name"] for p in puts} == {"orders", "transfers.outbound"}

    def test_a_confirm_tool_that_failed_enqueues_nothing_and_no_other_tool_does(self, bo_sim):
        puts = {p["tid"] for p in self.confirm_spans(bo_sim)}
        queue_puts_by_tools = {s["tid"] for s in bo_sim.spans if s["kind"] == "PRODUCER" and s["svc"].endswith("-service") and s["a"].get("bo.process") is None}
        assert queue_puts_by_tools == puts
        traces = by_trace(bo_sim.spans)
        for tid, ss in traces.items():
            tool = next((s for s in ss if s["name"].startswith("execute_tool apply_")), None)
            if tool and (tool["err"] or tool["a"].get("error.type")):
                assert tid not in puts and "ticket" not in tool["a"].get("gen_ai.tool.call.result", "").lower()
            if tool and tid in puts:
                assert not tool["err"]
        assert not [s for s in bo_sim.spans if s["name"].startswith("execute_tool") and not s["a"]["gen_ai.tool.name"].startswith("apply_")
                    and s["a"]["gen_ai.tool.name"] != "ask_trades_specialist" and "ticket" in s["a"].get("gen_ai.tool.call.result", "").lower() and s["a"]["gen_ai.tool.name"] in
                    ("list_pending_trades", "propose_trade_change", "propose_transfer", "propose_rebalance", "get_portfolio_breakdown")]

    def test_the_work_runs_in_traces_of_their_own_that_link_back_and_are_not_agentic(self, bo_sim):
        agentic = {s["tid"] for s in bo_sim.spans if "gen_ai.operation.name" in s["a"]}
        by_id = {(s["tid"], s["sid"]): s for s in bo_sim.spans}
        workers = [s for s in bo_roots(bo_sim.spans) if s["kind"] == "CONSUMER" and s["links"] and "ticket.id" in s["a"] and s["a"]["queue.attempt"] == 1]
        assert len(workers) >= 20
        for w in workers:
            assert w["tid"] not in agentic
            assert not any(k.startswith("gen_ai.") for s in spans_of(bo_sim.spans, w) for k in s["a"])
            producer = by_id[w["links"][0]]
            assert producer["tid"] != w["tid"] and producer["kind"] == "PRODUCER" and producer["a"]["ticket.id"] == w["a"]["ticket.id"]
            assert w["start"] >= producer["end"] and abs(w["a"]["queue.wait_ms"] - (w["start"] - producer["end"]) / MS) < 1
        assert not [s for s in bo_sim.spans if s["tid"] in agentic and "bo.process" in s["a"]]

    def test_the_conversations_are_the_same_with_and_without_the_back_office(self):
        end = START + 6 * 60 * MIN
        with_bo = generate(START, end, 300, 4)
        without = generate(START, end, 300, 4, back_office=False)
        # the only thing the back office adds to a conversation is the last turn in which the customer asks about the ticket (issue #43)
        before = lambda c: c["turns"][:-1] if c["turns"][-1][2] == "ticket status" else c["turns"]
        assert [(c["id"], c["cust"]["id"], [t[2:6] for t in before(c)]) for c in with_bo] == [(c["id"], c["cust"]["id"], [t[2:6] for t in c["turns"]]) for c in without]
        assert [c["turns"][0][0] for c in with_bo] == [c["turns"][0][0] for c in without]
        assert [before(c) for c in with_bo] == [c["turns"] for c in without]       # to the nanosecond: the back office draws only from its own random source
        assert any(c["tickets"] for c in with_bo) and any(c["turns"][-1][2] == "ticket status" for c in with_bo)

    def test_the_wait_in_a_queue_comes_from_the_backlog(self, monkeypatch):
        lo = START + 60 * MIN       # 08:00 Eastern, when balance changes are most frequent
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("payday", lo, lo + 30 * MIN, ambient={"sweeps": 300}, bo_slow={"network": 10})])
        sim = build(seed=22, hours=8, per_day=250)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []
        waits = sorted((s["start"], s["a"]["queue.wait_ms"]) for s in bo_roots(sim.spans)
                       if s["a"].get("messaging.destination.name") == "sweeps" and s["a"]["queue.attempt"] == 1 and not s["a"].get("queue.duplicate"))
        before = [w for t, w in waits if t < lo]
        during_end = [w for t, w in waits if lo + 20 * MIN <= t < lo + 80 * MIN]
        after = [w for t, w in waits if t > lo + 150 * MIN]
        assert max(before) < 4000 and max(after) < 4000                      # an idle worker picks up within the poll interval
        assert max(during_end) > 60_000                                       # a minute and more in the queue
        assert max(w for _, w in waits) > 10 * max(before)
        peak = max(range(len(waits)), key=lambda i: waits[i][1])
        assert all(waits[i][1] <= waits[i - 1][1] + 8000 for i in range(peak + 1, min(peak + 20, len(waits))) if waits[i][0] > waits[peak][0] and waits[i][1] > 4000)   # it drains, it does not grow again

    def test_an_order_trace_outlasts_a_slow_confirmation_publish(self, monkeypatch):
        """The order.confirmed publish is the last child of an order; when it is slow (rare, and on a rebalance leg there is no ticket update after it), the root still holds it."""
        dur = processes.dur
        monkeypatch.setattr(processes, "dur", lambda median, sigma=.4: 30 * MS if (median, sigma) == (3, .3) else dur(median, sigma))   # every publish takes 30 ms
        sim = build(seed=24, hours=6, per_day=250)
        assert any(s["name"] == "publish order.confirmed" for s in sim.spans)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []

    def test_one_account_is_worked_in_order_by_one_worker(self, bo_sim):
        for q in ("orders", "transfers.outbound", "sweeps"):
            by_worker = defaultdict(list)
            for s in bo_roots(bo_sim.spans):
                if s["a"].get("messaging.destination.name") == q:
                    by_worker[(s["svc"], s["a"]["messaging.destination.partition.id"] % {"orders": 4, "transfers.outbound": 2, "sweeps": 1}[q])].append(s)
            assert by_worker
            for ss in by_worker.values():
                ss.sort(key=lambda s: s["start"])
                assert all(a["end"] <= b["start"] for a, b in zip(ss, ss[1:]))   # a worker takes one message at a time

    def test_a_failed_attempt_is_retried_then_dead_lettered_and_an_operator_replays_it(self, monkeypatch):
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("venue down", START, START + 6 * 60 * MIN, bo_fail={"venue_timeout": 1.0})])
        sim = build(seed=23, hours=6, per_day=400)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []
        chains = defaultdict(list)
        for s in bo_roots(sim.spans):
            if s["a"].get("messaging.destination.name") == "orders" and "ticket.id" in s["a"] and not s["a"].get("queue.duplicate"):
                chains[s["a"]["ticket.id"]].append(s)
        full = [sorted(v, key=lambda s: s["start"]) for v in chains.values() if any(s["a"]["queue.attempt"] == 3 for s in v) and v[0]["a"].get("bo.process") == "order_execution"
                and v[2]["a"].get("order.status") != "rejected"]   # (compliance rejects an attempt at 1 %, whatever the venue does)
        assert full
        by_id = {(s["tid"], s["sid"]): s for s in sim.spans}
        for v in full:
            assert [s["a"]["queue.attempt"] for s in v[:3]] == [1, 2, 3]
            assert [s["a"]["queue.outcome"] for s in v[:3]] == ["retry", "retry", "dead_lettered"]
            for prev, nxt in zip(v, v[1:]):
                put = by_id[nxt["links"][0]]
                assert put["tid"] == prev["tid"] and put["name"] == f"publish orders.{'retry' if prev['a']['queue.outcome'] == 'retry' else 'dlq'}"
                assert nxt["start"] >= put["end"] and nxt["a"]["queue.wait_ms"] > 4000     # the back-off (or the operator) is the wait
            vs = [s for s in sim.spans if s["tid"] == v[0]["tid"] and s["name"] == "venue.send_order" and s["svc"] == "order-router"]   # (not the sale that funds a card shortfall)
            assert len(vs) == 1 and vs[0]["err"] and not v[0]["err"]                   # one error, on the call that failed; the consumer span carries the outcome
        replays = [s for v in full for s in v if s["a"].get("queue.replay")]
        assert replays and all(s["a"]["queue.attempt"] > 3 for s in replays)

    def test_status_requests_follow_the_processing_of_their_ticket(self, bo_sim):
        by_ticket = defaultdict(list)
        for s in bo_roots(bo_sim.spans):
            if s["a"]["bo.process"] == "ticket_status":
                by_ticket[s["a"]["ticket.id"]].append(s)
        assert len(by_ticket) >= 20
        order = {"queued": 0, "processing": 1, "retrying": 1, "completed": 2, "failed": 2, "dead_lettered": 2}
        by_id = {(s["tid"], s["sid"]): s for s in bo_sim.spans}
        answers = {s["tid"]: s for s in bo_sim.spans if s["name"] == "POST" and s["pid"] is None}
        final = 0
        for tid, ps in by_ticket.items():
            ps.sort(key=lambda s: s["start"])
            producer = by_id[ps[0]["links"][0]]
            answer = answers[producer["tid"]]
            assert 1000 <= (ps[0]["start"] - answer["end"]) / MS <= 3200                # the first request comes 1-3 s after the answer showed the ticket
            states = [p["a"]["ticket.state"] for p in ps]
            if "retrying" not in states:
                assert [order[x] for x in states] == sorted(order[x] for x in states)  # queued -> processing -> done, never backwards
            gaps = [(b["start"] - a["end"]) / 1e9 for a, b in zip(ps, ps[1:])]
            assert all(1 <= g <= 40 for g in gaps) and (len(gaps) < 4 or gaps[3] > gaps[0])   # the app backs off
            final += states[-1] in ("completed", "failed", "dead_lettered")
        assert final >= len(by_ticket) * .5                                              # most customers stay until the end
        assert any(s["a"]["ticket.state"] == "queued" and "queue.position" in s["a"] for ss in by_ticket.values() for s in ss)

    def test_every_process_makes_a_trace_of_the_size_the_ticket_asks_for(self, bo_sim):
        sizes = defaultdict(list)
        for r in bo_roots(bo_sim.spans):
            sizes[r["a"]["bo.process"] + ":" + r["name"]].append((len(spans_of(bo_sim.spans, r)), len({s["svc"] for s in spans_of(bo_sim.spans, r)})))
        for key, lo in (("settlement:process settlement.instructions", 100), ("cash_sweep:sweep.nightly_run", 100), ("pricing_valuation:pricing.nightly", 100),
                        ("order_execution:process orders", 18), ("cash_transfer:process transfers.outbound", 24), ("card_purchase:card_present purchase", 11)):
            assert sizes[key] and min(n for n, _ in sizes[key]) >= lo - (13 if key.startswith("order_execution") else 0), key
        assert max(n for v in sizes.values() for n, _ in v) > 18 * 5                       # the card-authorization traces top out at 18 spans
        assert max(s for n, s in sizes["order_execution:process orders"]) >= 6 and max(s for n, s in sizes["cash_transfer:process transfers.outbound"]) >= 6
        assert {"PRODUCER", "CONSUMER", "SERVER", "CLIENT", "INTERNAL"} <= {s["kind"] for s in bo_sim.spans if "bo.process" in s["a"]}

    def test_a_card_purchase_is_declined_when_funding_is_too_slow_and_the_trace_says_why(self, monkeypatch):
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("venue slow", START, START + 6 * 60 * MIN, bo_slow={"venue": 40, "funding": 8})])
        sim = build(seed=24, hours=6, per_day=250)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []
        declines = [r for r in bo_roots(sim.spans) if r["a"]["bo.process"] == "card_purchase" and r["a"]["authorization.response_code"] == "51"]
        assert declines
        for r in declines:
            ss = spans_of(sim.spans, r)
            fr = next(s for s in ss if s["name"] == "funding.request")
            assert fr["err"] and fr["a"]["funding.timed_out"] and r["a"]["authorization.lost_sale"]
            call = next(s for s in ss if s["name"] == "funding.call")
            assert (call["end"] - call["start"]) / MS <= 3100                        # the issuer's budget is not exceeded

    def test_an_error_is_recorded_once_on_the_call_that_failed(self, bo_sim):
        for r in bo_roots(bo_sim.spans):
            if r["a"]["bo.process"] in ("settlement", "card_purchase"):
                continue
            errs = [s for s in spans_of(bo_sim.spans, r) if s["err"]]
            assert not r["err"] and len(errs) <= 2, (r["a"]["bo.process"], [e["name"] for e in errs])   # a call and the server it called, as in a tool timeout

    def test_a_run_without_stories_has_no_payday_burst_and_every_back_office_story_is_listed(self):
        assert {"payday-sweep-burst", "venue-slow-afternoon", "sweep-worker-stuck", "bank-outage-ach-returns", "settlement-fails-spike"} <= set(beats.STORIES)
        for name in ("payday-sweep-burst", "venue-slow-afternoon", "sweep-worker-stuck", "bank-outage-ach-returns", "settlement-fails-spike"):
            assert beats.play(name, START)            # each plays from any start like the older stories do


@pytest.fixture(scope="module")
def busy():
    """A day with the failures that put tickets in many states: a venue and a bank that fail half of the time, and the workers of the orders and transfers queues stuck for 20 min."""
    mp = pytest.MonkeyPatch()
    mp.setattr(beats, "ACTIVE", [*beats.play("payday-sweep-burst", START + 2 * 60 * MIN),
                                 beats.Beat("outage", START + 4 * 60 * MIN, START + 14 * 60 * MIN, bo_fail={"venue_timeout": .5, "bank_down": .5}),
                                 beats.Beat("workers stuck", START + 5 * 60 * MIN, START + 5 * 60 * MIN + 20 * MIN, stuck=("orders", "transfers.outbound"))])
    yield build(seed=31, hours=18, per_day=700)
    mp.undo()


class TestCheckTicket:
    """Issue #43: the customer asks the Concierge where the ticket they were given stands; the TicketSpecialist's check_ticket tool reads what the back office did."""

    def checks(self, sim):
        """(tool span, spans of its trace) for every check_ticket call that returned a state."""
        out = []
        for ss in by_trace(sim.spans).values():
            tool = next((s for s in ss if s["a"].get("gen_ai.tool.name") == "check_ticket" and "gen_ai.tool.call.result" in s["a"]), None)
            if tool:
                out.append((tool, ss))
        return out

    def test_a_customer_who_was_just_given_a_ticket_asks_the_ticket_specialist(self, bo_sim):
        calls = self.checks(bo_sim)
        assert len(calls) >= 4
        for tool, ss in calls:
            names = {s["name"] for s in ss}
            assert {"execute_tool ask_ticket_specialist", "invoke_agent TicketSpecialist", "execute_tool check_ticket"} <= names
            ask = next(s for s in ss if s["name"] == "execute_tool ask_ticket_specialist")
            tid = tool["a"]["gen_ai.tool.call.arguments"]
            assert json.loads(tid)["ticket_id"] in ask["a"]["gen_ai.tool.call.arguments"]       # the Concierge passed the ticket id on
        # it is the last turn of a conversation that ends with the confirm that issued the ticket
        for c in bo_sim.convs:
            if c["turns"][-1][2] == "ticket status":
                assert len(c["turns"]) >= 2 and c["turns"][-2][2] in ("confirm trade", "confirm transfer", "rebalance: confirm") and len(c["turns"]) <= 6
                # the answer names the ticket, unless the tool timed out: then the customer gets an apology (a timeout can hit any tool call)
                assert c["tickets"][-1]["id"] in c["turns"][-1][5] or c["tickets"][-1]["id"] in c["turns"][-1][6] or c["turns"][-1][6].startswith("Sorry, I couldn't check your ticket")
            assert sum(t[2] == "ticket status" for t in c["turns"]) <= 1

    def test_the_answer_is_what_the_back_office_did_at_the_moment_the_tool_reads(self, busy):
        """The state in the tool result and in the status service's span is the state of the processing traces at the start of the read (validator R15), and the
        words of the answer say it."""
        assert validate(busy.spans, busy.logs, busy.lo, busy.hi) == []
        attempts = defaultdict(list)
        for s in busy.spans:
            if s["kind"] == "CONSUMER" and "ticket.id" in s["a"] and "queue.outcome" in s["a"] and not s["a"].get("queue.duplicate"):
                attempts[s["a"]["ticket.id"]].append((s["start"], s["end"], s["a"]["queue.outcome"]))
        from concierge.processes import ticket_state
        states, said = set(), {"queued": "queue", "processing": "processed", "retrying": "retried", "completed": "done", "failed": "rejected", "dead_lettered": "operations team"}
        for tool, ss in self.checks(busy):
            res = json.loads(tool["a"]["gen_ai.tool.call.result"])
            read = next(s for s in ss if s["name"] == "GET /v1/tickets/{ticket_id}")
            assert res["state"] == ticket_state(attempts[res["ticket_id"]], read["start"]) == read["a"]["ticket.state"]
            answer = json.loads(next(s for s in ss if s["name"] == "invoke_agent Concierge")["a"]["gen_ai.output.messages"])[0]["parts"][0]["content"]
            assert res["ticket_id"] in answer and said[res["state"]] in answer
            if res["state"] == "queued":
                assert res.get("queue_position", 0) >= 0 and "eta_seconds" in res
            states.add(res["state"])
        assert {"queued", "completed", "retrying"} <= states and len(states) >= 4          # the bursts show up in what customers are told

    def test_the_tool_only_reads_it_is_linked_to_the_queue_put_and_starts_after_it(self, bo_sim):
        by_id = {(s["tid"], s["sid"]): s for s in bo_sim.spans}
        for tool, ss in self.checks(bo_sim):
            read = next(s for s in ss if s["name"] == "GET /v1/tickets/{ticket_id}")
            assert len(read["links"]) == 1
            put = by_id[read["links"][0]]
            assert put["kind"] == "PRODUCER" and put["a"]["ticket.id"] == read["a"]["ticket.id"] and put["end"] <= read["start"] and put["tid"] != read["tid"]
            assert not [s for s in ss if s["kind"] == "PRODUCER"]                            # it puts nothing on a queue, and a new ticket is not issued
            assert "Queued as ticket" not in tool["a"]["gen_ai.tool.call.result"] and "Your ticket is" not in tool["a"]["gen_ai.tool.call.result"]
            assert read["pid"] is not None and read["svc"] == "ticket-status-service"

    def test_a_waiting_ticket_reads_the_queue_lag_and_a_finished_one_reads_the_ledger(self, busy):
        for tool, ss in self.checks(busy):
            state = json.loads(tool["a"]["gen_ai.tool.call.result"])["state"]
            names = {s["name"] for s in ss if s["svc"] in ("ticket-status-service", "ops-queue", "ledger-service")}
            assert ("consumer_group.lag" in names) == (state in ("queued", "retrying", "processing"))
            assert ("ledger.lookup" in names) == (state == "completed")

    def test_the_ticket_specialist_is_an_ordinary_agent_run_with_an_answer(self, bo_sim):
        for tool, ss in self.checks(bo_sim):
            spec = next(s for s in ss if s["name"] == "invoke_agent TicketSpecialist")
            assert spec["svc"] == "ticket-specialist" and spec["a"]["gen_ai.output.messages"] and spec["a"]["gen_ai.system_instructions"]
            assert spec["a"]["gen_ai.conversation.id"] == tool["a"]["gen_ai.conversation.id"]
            assert catalog.TOOLS["check_ticket"][0] == "ticket-status-service"

    def test_a_check_that_times_out_is_recovered_like_any_other_tool_and_reads_no_state(self, monkeypatch):
        monkeypatch.setattr(beats, "ACTIVE", [beats.Beat("t", START, START + 24 * 60 * MIN, tool_timeout={"check_ticket": 1.0})])
        sim = build(seed=32, hours=24, per_day=700)
        assert validate(sim.spans, sim.logs, sim.lo, sim.hi) == []
        timed = [s for s in sim.spans if s["a"].get("gen_ai.tool.name") == "check_ticket" and s["a"].get("error.type") == "ToolTimeoutError"]
        assert timed and all("gen_ai.tool.call.result" not in s["a"] for s in timed)
        for s in timed:
            ss = [x for x in sim.spans if x["tid"] == s["tid"]]
            assert next(x for x in ss if x["name"] == "invoke_agent Concierge")["a"]["gen_ai.output.messages"]       # the Concierge still answers (R9)
            assert not any(x["name"] == "GET /v1/tickets/{ticket_id}" and "ticket.state" in x["a"] for x in ss)

    def test_a_dense_hour_still_has_customers_who_ask(self):
        """The same customers come back within minutes in a dense run, and a status turn needs room before the next conversation of its customer. Once a check
        was turned down for 5 minutes of room that it does not need, so a showcase hour with 33 tickets had one (this is that hour, 2026-10-27T18:00Z)."""
        from concierge.traffic import hour_weights, usable_end
        lo = parse_utc("2026-10-27T18:00Z")
        plays = beats.showcase(list(beats.STORIES), 391286977, lo, usable_end(lo + 60 * MIN))
        beats.ACTIVE[:] = [b for n, at, k in plays for b in beats.play(n, at, k)]
        convs = generate(lo, lo + 60 * MIN, 240 / max(hour_weights()), 323074599, 300, pool_seed=1, showcase=True)
        tickets = sum(len(c["tickets"]) for c in convs)
        asked = [c for c in convs if c["turns"][-1][2] == "ticket status"]
        assert tickets >= 30 and len(asked) >= 4
        by_cust = defaultdict(list)
        for c in convs:
            by_cust[c["cust"]["id"]].append((c["turns"][0][0], c["turns"][-1][1]))
        for spans in by_cust.values():
            spans.sort()
            assert all(a_end <= b_start for (_, a_end), (b_start, _) in zip(spans, spans[1:]))    # the extra turn never overlaps the customer's next conversation
