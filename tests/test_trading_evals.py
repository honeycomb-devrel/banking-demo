"""tools.emit_trading_evals: evaluation log records for two real traces in trading-system-app."""
import json

import pytest

from tools import emit_trading_evals as ev


@pytest.mark.parametrize("target", sorted(ev.TARGETS))
def test_each_target_has_the_three_scores_and_never_an_agent_operation(target):
    """README pitfall 1: an operation name on a log record makes Honeycomb count one more agent run."""
    recs = ev.records(target)
    assert [r["gen_ai.evaluation.name"] for r in recs] == ["completeness", "relevance", "hallucination"]
    for r in recs:
        assert "gen_ai.operation.name" not in r
        assert 0 <= r["gen_ai.evaluation.score.value"] <= 1
        assert r["gen_ai.evaluation.explanation"]
        good = r["gen_ai.evaluation.score.value"] <= 0.2 if r["gen_ai.evaluation.name"] == "hallucination" \
            else r["gen_ai.evaluation.score.value"] >= 0.7
        assert r["gen_ai.evaluation.score.label"] == ("pass" if good else "fail")  # lower is better only for hallucination


def test_dry_run_prints_the_records_and_needs_no_key(capsys):
    ev.main(["add_cash", "--dry-run"])
    printed = capsys.readouterr().out
    for r in ev.records("add_cash"):
        assert json.dumps(r, indent=2) in printed


@pytest.mark.parametrize("argv", [[], ["nope"], ["add_cash", "pending_trades"]])
def test_usage_error_for_a_missing_or_unknown_target(argv):
    with pytest.raises(SystemExit, match="Usage"):
        ev.main(argv)


def test_sending_needs_the_trading_key():
    with pytest.raises(SystemExit, match="TRADING_HONEYCOMB_API_KEY"):
        ev.main(["add_cash"])


def test_sent_log_records_point_at_the_scored_span_and_carry_no_operation(monkeypatch, capsys):
    sent = {}

    class Exporter:
        def __init__(self, endpoint, headers):
            sent.update(endpoint=endpoint, headers=headers, records=[])

        def export(self, batch):
            sent["records"] += [b.log_record for b in batch]
            return type("R", (), {"name": "SUCCESS"})()

        def shutdown(self): pass
        def force_flush(self, timeout_millis=None): return True

    monkeypatch.setattr(ev, "OTLPLogExporter", Exporter)
    monkeypatch.setenv("TRADING_HONEYCOMB_API_KEY", "key-t")
    ev.main(["pending_trades"])
    target = ev.TARGETS["pending_trades"]
    assert sent["endpoint"] == "https://api.honeycomb.io/v1/logs" and sent["headers"] == {"x-honeycomb-team": "key-t"}
    assert len(sent["records"]) == 3
    for r in sent["records"]:
        assert (r.trace_id, r.span_id, r.timestamp) == (target["trace_id"], target["span_id"], target["end_ns"])
        assert r.attributes["event.name"] == "gen_ai.evaluation.result"
        assert "gen_ai.operation.name" not in r.attributes
    assert "sent 3" in capsys.readouterr().out
