"""Card-authorization traces (baseline and latency spikes) and their two command lines."""
from collections import defaultdict

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from common import runlog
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
            assert root.resource.attributes["run.id"] == "run-test"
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


def test_only_terminal_services_need_an_ingest_key():
    m.init("run-test")
    m.tracer("fraud-service")  # built for timing only; has no exporter
    with pytest.raises(SystemExit, match="HONEYCOMB_API_KEY"):
        m.tracer("pos-terminal")
    m.init(None)


class TestCommandLines:
    @pytest.fixture
    def exporters(self, monkeypatch):
        """One in-memory exporter per run (a run shuts its exporter down when it ends), newest last."""
        made, real_init = [], m.init

        def init(run_id):
            made.append(InMemorySpanExporter())
            real_init(run_id, exporter=made[-1])
        monkeypatch.setattr(m, "init", init)
        yield made
        real_init(None)

    def log(self):
        return runlog.RUNS_LOG.read_text().splitlines()

    def test_dry_run_prints_the_window_and_writes_nothing(self, capsys):
        baseline.main(["--start", "2025-01-06T12:00Z", "--hours", "2", "--rate", "0.5", "--dry-run"])
        assert "2025-01-06T12:00:00Z -> 2025-01-06T14:00:00Z (2.0 h, ~3600 traces)" in capsys.readouterr().out
        assert not runlog.RUNS_LOG.exists()

    def test_a_window_in_the_future_is_refused(self):
        with pytest.raises(SystemExit, match="future"):
            baseline.main(["--start", "2999-01-01T00:00Z", "--dry-run"])
        with pytest.raises(SystemExit, match="future"):
            outliers.main(["--run-id", "r", "--major", "2999-01-01T00:00Z", "--dry-run"])

    def test_outliers_need_a_spike(self):
        with pytest.raises(SystemExit, match="at least one"):
            outliers.main(["--run-id", "r", "--dry-run"])

    def test_baseline_then_outliers_share_one_run_id_and_are_recorded(self, exporters):
        baseline.main(["--start", "2025-01-06T12:00Z", "--hours", "0.01", "--rate", "2"])
        (line,) = self.log()
        run_id = line.split("run_id=")[1].split()[0]
        n = int(line.split("traces=")[1].split()[0])
        assert n > 20 and n == sum(1 for s in exporters[0].get_finished_spans() if s.parent is None)
        assert "window=2025-01-06T12:00:00Z..2025-01-06T12:00:36Z" in line

        outliers.main(["--run-id", run_id, "--moderate", "2025-01-06T12:30Z", "--major", "2025-01-06T14:00Z"])
        spans = exporters[1].get_finished_spans()
        roots = [s for s in spans if s.parent is None]
        assert {s.resource.attributes["run.id"] for s in spans} == {run_id}
        assert {s.attributes["customer.segment"] for s in roots} == {"fleet"}
        assert {s.attributes["merchant.name"] for s in roots} == {"QuickFuel Truck Plaza"}
        out_line = self.log()[1]
        assert f"run_id={run_id} outlier_traces={len(roots)} " in out_line
        assert "spikes=moderate@2025-01-06T12:30:00Z,major@2025-01-06T14:00:00Z" in out_line
