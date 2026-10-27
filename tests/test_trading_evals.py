"""tools.emit_trading_evals: evaluation log records for two real traces in trading-system-app."""
import json

import pytest

from common import runlog
from tools import emit_trading_evals as ev


def runs_log():
    return runlog.RUNS_LOG.read_text() if runlog.RUNS_LOG.exists() else ""


@pytest.fixture
def trading(monkeypatch):
    """The key for trading-system-app and the name of its environment, as .env holds them."""
    monkeypatch.setenv("TRADING_HONEYCOMB_API_KEY", "key-t")
    monkeypatch.setenv("TRADING_HONEYCOMB_ENV_NAME", "Trading-System-App")


@pytest.fixture
def exporter(monkeypatch):
    """Replaces OTLPLogExporter. The dict holds what was sent; set "result" to FAILURE to make Honeycomb reject it."""
    sent = {"records": []}

    class Exporter:
        def __init__(self, endpoint, headers):
            sent.update(endpoint=endpoint, headers=headers)

        def export(self, batch):
            sent["records"] += [b.log_record for b in batch]
            return type("R", (), {"name": sent.get("result", "SUCCESS")})()

        def shutdown(self): pass

    monkeypatch.setattr(ev, "OTLPLogExporter", Exporter)
    return sent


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


@pytest.mark.parametrize("argv", [[], ["nope"], ["add_cash", "pending_trades"], ["add_cash", "--dryrun"], ["--dry-run"]])
def test_a_missing_unknown_or_misspelled_argument_is_a_usage_error_and_sends_nothing(argv, trading, exporter):
    with pytest.raises(SystemExit) as e:
        ev.main(argv)
    assert e.value.code == 2 and exporter["records"] == [] and runs_log() == ""


def test_sending_needs_the_trading_key_and_the_name_of_its_environment(monkeypatch, exporter):
    with pytest.raises(SystemExit, match="TRADING_HONEYCOMB_API_KEY"):
        ev.main(["add_cash"])
    monkeypatch.setenv("TRADING_HONEYCOMB_API_KEY", "key-t")
    with pytest.raises(SystemExit, match="TRADING_HONEYCOMB_ENV_NAME"):
        ev.main(["add_cash"])
    monkeypatch.setenv("TRADING_HONEYCOMB_ENV_NAME", "ai-in-finance")   # a key for another environment
    with pytest.raises(SystemExit, match="belong to trading-system-app"):
        ev.main(["add_cash"])
    assert exporter["records"] == [] and runs_log() == ""


def test_sent_log_records_point_at_the_scored_span_and_carry_no_operation(trading, exporter, capsys):
    ev.main(["pending_trades"])
    target = ev.TARGETS["pending_trades"]
    assert exporter["endpoint"] == "https://api.honeycomb.io/v1/logs" and exporter["headers"] == {"x-honeycomb-team": "key-t"}
    assert len(exporter["records"]) == 3
    for r in exporter["records"]:
        assert (r.trace_id, r.span_id, r.timestamp) == (target["trace_id"], target["span_id"], target["end_ns"])
        assert r.attributes["event.name"] == "gen_ai.evaluation.result"
        assert "gen_ai.operation.name" not in r.attributes
    assert "sent 3" in capsys.readouterr().out


def test_a_send_is_logged_and_a_second_send_of_the_same_target_is_refused_unless_forced(trading, exporter):
    ev.main(["add_cash"])
    (line,) = runs_log().splitlines()
    assert " trading-evals " in line and line.endswith("env=trading-system-app target=add_cash records=3")
    with pytest.raises(SystemExit, match="duplicates the records"):
        ev.main(["add_cash"])
    assert len(exporter["records"]) == 3
    ev.main(["pending_trades"])          # another target is free
    ev.main(["add_cash", "--resend"])
    assert len(exporter["records"]) == 6 + 3 and len(runs_log().splitlines()) == 3


def test_a_rejected_send_is_logged_as_failed_and_blocks_a_second_send(trading, exporter):
    exporter["result"] = "FAILURE"
    with pytest.raises(SystemExit, match="did not accept"):
        ev.main(["add_cash"])
    assert runs_log().rstrip().endswith("target=add_cash records=3 status=failed batches=0/1")
    with pytest.raises(SystemExit, match="duplicates the records"):
        ev.main(["add_cash"])
