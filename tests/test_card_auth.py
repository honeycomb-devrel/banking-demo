"""Card-authorization traces (baseline and latency spikes) and their two command lines."""
import time
from collections import defaultdict

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from opentelemetry.trace import set_span_in_context

from common import runlog
from common.timeutil import MIN, fmt_utc
from card_auth import baseline, model as m, outliers

T0 = 1_736_164_800 * 10**9  # 2025-01-06T12:00Z
ROOTS = {"pos-terminal", "checkout-web"}


@pytest.fixture
def exporter():
    exp = InMemorySpanExporter()
    m.init("run-test", exporter=exp)
    m.rng.seed(42)
    yield exp
    m.init(None)


def traces(exp):
    out = defaultdict(list)
    for s in exp.get_finished_spans():
        out[s.context.trace_id].append(s)
    return list(out.values())


def root_of(ss):
    (root,) = [s for s in ss if s.parent is None]
    return root


def card_with(program_stand_in, node="gw-mc-02"):
    return next(c for c in m.CARDS if c["_route"][5] == node and c["program.stand_in_enabled"] is program_stand_in)


def test_pick_follows_the_weights_also_when_they_do_not_add_up_to_one():
    m.rng.seed(7)
    options = [("a", .20), ("b", .25), ("c", .30)]   # the weights of PLATFORMS[1:]: they add up to .75
    n = 60_000
    drawn = [m.pick(options)[0] for _ in range(n)]
    for name, share in (("a", .20 / .75), ("b", .25 / .75), ("c", .30 / .75)):
        assert abs(drawn.count(name) / n - share) < .01


class TestNormalTraffic:
    @pytest.fixture
    def normal(self, exporter):
        results = [m.emit(T0 + i * 10**9) for i in range(300)]
        return results, traces(exporter)

    def test_nothing_is_late_or_times_out(self, normal):
        results, _ = normal
        assert not any(late or timed_out for late, timed_out, _ in results)

    def test_each_trace_has_one_root_in_a_terminal_service_and_children_stay_inside_their_parents(self, normal):
        _, all_traces = normal
        assert len(all_traces) == 300
        for ss in all_traces:
            root = root_of(ss)
            assert root.resource.attributes["service.name"] in ROOTS
            assert root.resource.attributes["build.id"] == "run-test"
            by_id = {s.context.span_id: s for s in ss}
            for s in ss:
                assert s.end_time >= s.start_time
                if s.parent:
                    p = by_id[s.parent.span_id]
                    assert p.start_time <= s.start_time and s.end_time <= p.end_time

    def test_ecommerce_uses_the_web_checkout_and_everything_else_the_terminal(self, normal):
        _, all_traces = normal
        seen = set()
        for ss in all_traces:
            root = root_of(ss)
            ecommerce = root.attributes["payment.entry_mode"] == "ecommerce"
            assert (root.resource.attributes["service.name"] == "checkout-web") is ecommerce
            seen.add(ecommerce)
        assert seen == {True, False}

    def test_an_approved_authorization_posts_a_ledger_hold_and_a_decline_does_not(self, normal):
        _, all_traces = normal
        outcomes = set()
        for ss in all_traces:
            decision = root_of(ss).attributes["authorization.decision"]
            held = any(s.name == "post_authorization_hold" for s in ss)
            assert held is (decision == "approved")
            outcomes.add(decision)
        assert outcomes == {"approved", "declined"}


class TestSpikes:
    MAJOR = (34000, 1.0)  # the top of the ramp: every affected response waits

    def emit(self, exporter, card, spike=MAJOR, n=20):
        out = [m.emit(T0 + i * 10**9, spike=spike, cust=card, st=m.rng.choice(m.FLEET_STORES)) for i in range(n)]
        return out, [root_of(ss) for ss in traces(exporter)]

    def test_a_program_with_stand_in_is_approved_by_the_network_at_the_issuer_budget(self, exporter):
        results, roots = self.emit(exporter, card_with(True))
        assert all(late and not timed_out for late, timed_out, _ in results)
        for r in roots:
            assert r.attributes["authorization.response_code"] == "00" and r.attributes["authorization.decision"] == "approved"
            assert r.attributes["stand_in.liability_usd"] == r.attributes["payment.amount"] > 0
            assert (r.end_time - r.start_time) / 1e6 < 5000  # the terminal never waits for the 30 s issuer

    def test_a_program_without_stand_in_waits_for_the_acquirer_to_time_out_and_declines(self, exporter):
        results, roots = self.emit(exporter, card_with(False))
        assert all(late and timed_out for late, timed_out, _ in results)
        for r in roots:
            assert r.attributes["authorization.response_code"] == "91" and r.attributes["authorization.decision"] == "declined"
            assert r.attributes["authorization.lost_sale"] is True and r.status.status_code.name == "ERROR"
            assert 30000 <= (r.end_time - r.start_time) / 1e6 < 30200  # the acquirer's 30 s limit, plus the response path

    def test_the_spike_only_slows_the_degraded_gateway_node(self, exporter):
        results, _ = self.emit(exporter, card_with(True, node="gw-visa-01"))
        assert not any(late for late, _, _ in results)

    def test_a_spike_marks_the_session_pool_of_the_degraded_link(self, exporter):
        self.emit(exporter, card_with(True), n=5)
        waits = [s for ss in traces(exporter) for s in ss if s.name == "mip.session.acquire"]
        assert len(waits) == 5
        for s in waits:
            assert s.attributes["network.link.state"] == "degraded" and s.attributes["gateway.session_pool.wait_ms"] > 25000


class TestOfflineChecks:
    """The Checker that a real run uses: it keeps root spans and reports what is wrong with a trace."""
    W = [(0, 10**12)]

    @pytest.fixture(autouse=True)
    def run(self):
        m.init("run-test")
        yield
        m.init(None)

    def trace(self, root=(100, 900), child=(200, 800)):
        root_span = m.tracer("pos-terminal").start_span("root", start_time=root[0])
        child_span = m.tracer("issuer-gateway").start_span("child", context=set_span_in_context(root_span), start_time=child[0])
        child_span.end(end_time=child[1])
        root_span.end(end_time=root[1])

    def test_a_good_trace_gives_its_root_and_no_error(self):
        self.trace()
        roots, errs = m.CHECK.result(self.W)
        assert [r.name for r in roots] == ["root"] and errs == []

    def test_a_span_that_ends_before_it_starts_is_an_error(self):
        self.trace(child=(200, 150))
        assert [e.split()[0] for e in m.CHECK.result(self.W)[1]] == ["R1"]

    def test_a_span_longer_than_ten_minutes_is_an_error_and_ten_minutes_is_not(self):
        self.trace(root=(0, m.MAX_SPAN), child=(0, 5))
        assert m.CHECK.result(self.W)[1] == []
        self.trace(root=(0, m.MAX_SPAN + 1), child=(0, 5))
        assert len(m.CHECK.result(self.W)[1]) == 1

    def test_a_child_that_starts_before_its_parent_is_an_error(self):
        self.trace(child=(99, 800))
        assert [e.split()[0] for e in m.CHECK.result(self.W)[1]] == ["R2"]

    def test_a_child_that_outlives_its_parent_is_allowed_because_only_roots_are_exported(self):
        self.trace(child=(200, 5000))
        assert m.CHECK.result(self.W)[1] == []

    def test_a_span_that_never_ends_is_an_error(self):
        m.tracer("pos-terminal").start_span("forgotten", start_time=1)
        assert "never ended" in m.CHECK.result(self.W)[1][0]

    def test_a_root_must_start_inside_a_window_on_either_side(self):
        self.trace(root=(100, 900), child=(200, 800))
        assert m.CHECK.result([(100, 101)])[1] == []                     # the first nanosecond of the window
        assert len(m.CHECK.result([(101, 200)])[1]) == 1                  # one ns before the window
        assert len(m.CHECK.result([(0, 100)])[1]) == 1                    # the window ends where the root starts (end is exclusive)


class FakeExporter:
    """Stands in for OTLPSpanExporter. Records the batches."""
    instances = []

    def __init__(self, endpoint, headers):
        self.endpoint, self.headers, self.batches = endpoint, headers, []
        FakeExporter.instances.append(self)

    def export(self, batch):
        self.batches.append(list(batch))
        return type("R", (), {"name": "FAILURE" if FakeExporter.reject else "SUCCESS"})()

    def shutdown(self): pass


class TestCommandLines:
    OLD = ["--max-age-days", "99999"]   # the tests use fixed dates in 2025

    @pytest.fixture(autouse=True)
    def sending(self, monkeypatch):
        """A key and an environment name in place, and a fake exporter that records what a run sends."""
        FakeExporter.instances, FakeExporter.reject = [], False
        monkeypatch.setattr(m, "OTLPSpanExporter", FakeExporter)
        monkeypatch.setenv("HONEYCOMB_API_KEY", "AI-in-Finance:key-1")
        yield
        m.init(None)

    def sent(self):
        return [s for e in FakeExporter.instances for b in e.batches for s in b]

    def log(self):
        return runlog.RUNS_LOG.read_text().splitlines() if runlog.RUNS_LOG.exists() else []

    def base(self, *more, hours="0.01"):
        baseline.main(["--start", "2025-01-06T12:00Z", "--hours", hours, "--rate", "2", *self.OLD, *more])

    def test_dry_run_prints_the_window_and_needs_no_key_and_writes_nothing(self, capsys, monkeypatch):
        monkeypatch.delenv("HONEYCOMB_API_KEY")
        baseline.main(["--start", "2025-01-06T12:00Z", "--hours", "2", "--rate", "0.5", "--dry-run", *self.OLD])
        assert "2025-01-06T12:00:00Z -> 2025-01-06T14:00:00Z (2.0 h, ~3600 traces)" in capsys.readouterr().out
        assert not runlog.RUNS_LOG.exists() and self.sent() == []

    def test_a_window_that_ended_less_than_an_hour_ago_is_refused_and_one_that_ended_an_hour_ago_is_not(self):
        now = time.time_ns()
        for args, fn in ((lambda t: ["--start", fmt_utc(t - 30 * MIN), "--hours", "0.01"], baseline.main),
                         (lambda t: ["--build-id", "r", "--major", fmt_utc(t - 30 * MIN)], outliers.main)):
            with pytest.raises(SystemExit, match="less than 1 h"):
                fn([*args(now), "--dry-run"])             # ended 30 min ago (the outlier spike is 6 min, the baseline 36 s)
            fn([*args(now - 90 * MIN), "--dry-run"])     # ended well over an hour ago
        with pytest.raises(SystemExit, match="less than 1 h"):
            baseline.main(["--start", "2999-01-01T00:00Z", "--dry-run"])

    def test_a_window_older_than_the_age_limit_is_refused(self):
        day = 24 * 60 * MIN
        old = lambda days: ["--start", fmt_utc(time.time_ns() - days * day), "--hours", "0.01", "--dry-run"]
        baseline.main(old(29))
        with pytest.raises(SystemExit, match="more than 30 days ago"):
            baseline.main(old(31))
        with pytest.raises(SystemExit, match="more than 30 days ago"):
            outliers.main(["--build-id", "r", "--major", fmt_utc(time.time_ns() - 31 * day), "--dry-run"])

    def test_outliers_need_a_spike(self):
        with pytest.raises(SystemExit, match="at least one"):
            outliers.main(["--build-id", "r", "--dry-run"])

    def test_sending_needs_a_key_that_honeycomb_knows(self, monkeypatch):
        for key, message in ((None, "HONEYCOMB_API_KEY"), ("unknown", "Could not ask Honeycomb")):
            monkeypatch.delenv("HONEYCOMB_API_KEY", raising=False)
            if key:
                monkeypatch.setenv("HONEYCOMB_API_KEY", key)
            with pytest.raises(SystemExit, match=message):
                self.base()
            with pytest.raises(SystemExit, match=message):
                outliers.main(["--build-id", "r", "--major", "2025-01-06T14:00Z", *self.OLD])
        assert self.log() == [] and self.sent() == []

    def test_baseline_then_outliers_share_one_build_id_send_only_roots_and_are_recorded_with_their_environment(self):
        self.base()
        (line,) = self.log()
        build_id = line.split("build_id=")[1].split()[0]
        n = int(line.split("traces=")[1].split()[0])
        assert " baseline " in line and "env=ai-in-finance " in line and "status=" not in line
        assert "window=2025-01-06T12:00:00Z..2025-01-06T12:00:36Z" in line
        spans = self.sent()
        assert n > 20 and len(spans) == n and all(s.parent is None for s in spans)   # one span per trace: the children were only checked
        assert {s.name for s in spans} == {"card_present purchase", "ecommerce checkout"}
        assert FakeExporter.instances[0].headers == {"x-honeycomb-team": "AI-in-Finance:key-1"}

        FakeExporter.instances = []
        outliers.main(["--build-id", build_id, "--moderate", "2025-01-06T12:30Z", "--major", "2025-01-06T14:00Z", *self.OLD])
        spans = self.sent()
        assert {s.resource.attributes["build.id"] for s in spans} == {build_id} and all(s.parent is None for s in spans)
        assert {s.attributes["customer.segment"] for s in spans} == {"fleet"}
        assert {s.attributes["merchant.name"] for s in spans} == {"QuickFuel Truck Plaza"}
        out_line = self.log()[1]
        assert f"build_id={build_id} env=ai-in-finance outlier_traces={len(spans)} " in out_line
        assert "spikes=moderate@2025-01-06T12:30:00Z,major@2025-01-06T14:00:00Z" in out_line
        assert "window=2025-01-06T12:30:00Z..2025-01-06T12:40:00Z,2025-01-06T14:00:00Z..2025-01-06T14:06:00Z" in out_line

    def test_the_same_baseline_window_cannot_be_sent_twice_but_other_environments_and_later_windows_can(self, monkeypatch):
        self.base()
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            self.base()
        monkeypatch.setenv("HONEYCOMB_API_KEY", "other-env:key-2")
        self.base()
        monkeypatch.setenv("HONEYCOMB_API_KEY", "AI-IN-FINANCE:key-3")     # another capitalisation of the first environment
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            self.base()
        baseline.main(["--start", "2025-01-06T13:00Z", "--hours", "0.01", "--rate", "2", *self.OLD])
        assert len(self.log()) == 3

    def test_outliers_may_sit_on_a_baseline_window_but_not_on_an_earlier_outlier(self):
        self.base(hours="2")
        build_id = self.log()[0].split("build_id=")[1].split()[0]
        spike = lambda *a: outliers.main(["--build-id", build_id, *a, *self.OLD])
        spike("--moderate", "2025-01-06T12:30Z")
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            spike("--moderate", "2025-01-06T12:35Z")            # inside the first spike (12:30-12:40)
        spike("--moderate", "2025-01-06T12:40Z")                # starts exactly where the first one ends
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            spike("--major", "2025-01-06T13:00Z", "--moderate", "2025-01-06T12:45Z")   # one free spike and one that overlaps: none is sent

    def test_a_dry_run_warns_about_an_overlap(self, capsys):
        self.base()
        capsys.readouterr()
        baseline.main(["--start", "2025-01-06T12:00Z", "--hours", "0.01", "--dry-run", *self.OLD])
        assert "WARNING: the window overlaps a run already in runs.log for env ai-in-finance" in capsys.readouterr().out

    def test_a_rejected_batch_leaves_a_failed_line_that_blocks_the_window_and_is_not_reported_as_a_success(self, capsys):
        FakeExporter.reject = True
        with pytest.raises(SystemExit, match="did not accept every batch"):
            self.base()
        (line,) = self.log()
        assert line.endswith(" status=failed batches=0/1") and "window=2025-01-06T12:00:00Z..2025-01-06T12:00:36Z" in line
        FakeExporter.reject = False
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            self.base()

    def test_a_failed_offline_check_sends_and_records_nothing(self, capsys, monkeypatch):
        real = m.emit
        def broken(t0, **kw):
            out = real(t0, **kw)
            m.tracer("pos-terminal").start_span("forgotten", start_time=t0)   # never ended
            return out
        monkeypatch.setattr(m, "emit", broken)
        with pytest.raises(SystemExit) as e:
            self.base()
        assert e.value.code == 1 and "VALIDATION FAILED" in capsys.readouterr().out
        assert self.sent() == [] and self.log() == []
