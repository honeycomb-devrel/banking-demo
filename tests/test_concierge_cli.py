"""The concierge command line: the guards that keep simulated data out of the wrong place, and the runs.log record."""
import re
import time

import pytest

from common import runlog
from common.timeutil import MIN, fmt_utc, parse_utc
from concierge import backfill, cli

PAST = ["--start", "2025-01-06T12:00Z", "--hours", "1", "--per-day", "100"]


class FakeExporter:
    """Stands in for OTLPSpanExporter and OTLPLogExporter. Records what it was given."""
    instances = []

    def __init__(self, endpoint, headers, result="SUCCESS"):
        self.endpoint, self.headers, self.batches, self.result = endpoint, headers, [], result
        FakeExporter.instances.append(self)

    def export(self, batch):
        self.batches.append(list(batch))
        return type("R", (), {"name": self.result})()

    def shutdown(self):
        pass


@pytest.fixture
def sent(monkeypatch):
    """Replaces cli.send with a recorder, so a test can see whether anything would have been sent."""
    calls = []
    monkeypatch.setattr(cli, "send", lambda key: calls.append(key))
    return calls


def runs_log():
    return runlog.RUNS_LOG.read_text() if runlog.RUNS_LOG.exists() else ""


def test_dry_run_checks_and_reports_but_sends_and_records_nothing(sent, capsys):
    cli.main([*PAST, "--dry-run"])
    out = capsys.readouterr().out
    assert "validation passed" in out and "first 20 conversations" in out
    assert sent == [] and runs_log() == ""


def test_story_dry_run_lists_the_runaway_conversations_and_without_story_there_are_none(sent, capsys):
    day = ["--start", "2026-09-22T04:00Z", "--hours", "24", "--per-day", "30", "--dry-run"]
    n = cli.main([*day, "--story"])
    out = capsys.readouterr().out
    assert 5 <= n[3] <= 8 and "conversations with a runaway valuation turn (context limit 200,000 tokens)" in out and out.count("specialist ContextWindowExceededError") == n[3]
    assert cli.main(day)[3] == 0 and "runaway" not in capsys.readouterr().out
    # --runaway starts them in any window, here far from the story dates, at 6/24 of the per-day count
    n = cli.main(["--start", "2025-01-06T12:00Z", "--hours", "6", "--per-day", "30", "--runaway", "16-16", "--dry-run"])
    assert n[3] == 4


def test_start_is_required():
    with pytest.raises(SystemExit) as e:
        cli.main(["--dry-run"])
    assert e.value.code == 2


def test_more_customers_than_names_are_refused_before_anything_is_built(sent):
    cli.main([*PAST, "--customers", "480", "--dry-run"])
    with pytest.raises(SystemExit, match="480 different customer names"):
        cli.main([*PAST, "--customers", "481", "--dry-run"])


def test_a_window_that_ends_less_than_an_hour_ago_is_refused(sent):
    recent = fmt_utc(time.time_ns() - 90 * MIN)  # a 1 h window starting 90 min ago ends 30 min ago
    with pytest.raises(SystemExit, match="less than 1 h"):
        cli.main(["--start", recent, "--hours", "1", "--dry-run"])
    just_ok = fmt_utc(time.time_ns() - 130 * MIN)
    cli.main(["--start", just_ok, "--hours", "1", "--dry-run"])


@pytest.mark.parametrize("args,key,message", [
    ([], "k", "--env-name"),                                       # no environment named
    (["--env-name", "sim"], None, "SIM_HONEYCOMB_API_KEY"),        # no key
    (["--env-name", "trading-system-app"], "k", "trading-system-app"),
])
def test_sending_is_refused_without_an_environment_a_key_or_with_the_real_app(sent, monkeypatch, args, key, message):
    if key:
        monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", key)
    with pytest.raises(SystemExit, match=message):
        cli.main([*PAST, *args])
    assert sent == [] and runs_log() == ""


def test_a_send_is_recorded_and_the_same_window_cannot_be_sent_twice(sent, monkeypatch):
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "key-1")
    cli.main([*PAST, "--env-name", "sim-a"])
    assert sent == ["key-1"]
    (line,) = runs_log().splitlines()
    assert " concierge-sim " in line and "env=sim-a " in line
    assert "window=2025-01-06T12:00:00Z..2025-01-06T13:00:00Z" in line

    with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
        cli.main([*PAST, "--env-name", "sim-a"])
    # a different environment is empty, and the next hour in the same environment is free
    cli.main([*PAST, "--env-name", "sim-b"])
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--env-name", "sim-a"])
    assert len(sent) == 3 and len(runs_log().splitlines()) == 3


def test_the_seed_is_random_per_run_printed_and_recorded_and_a_given_seed_reproduces_a_run(sent, monkeypatch, capsys):
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "key-1")
    seeds = []
    for _ in range(2):
        cli.main([*PAST, "--dry-run"])
        seeds.append(re.search(r"seed (\d+)", capsys.readouterr().out).group(1))
    assert seeds[0] != seeds[1]
    n = [cli.main([*PAST, "--seed", "7", "--dry-run"]) for _ in range(2)]
    assert n[0] == n[1] and "seed 7" in capsys.readouterr().out
    cli.main([*PAST, "--env-name", "sim-a"])
    (line,) = runs_log().splitlines()
    assert re.search(r"window=\S+ seed=\d+$", line)
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--seed", "42", "--env-name", "sim-a"])
    assert runs_log().splitlines()[1].endswith(" seed=42")


def test_a_failed_validation_sends_and_records_nothing(sent, monkeypatch, capsys):
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "key-1")
    monkeypatch.setattr(cli, "validate", lambda *a: ["R2 something is wrong"])
    with pytest.raises(SystemExit) as e:
        cli.main([*PAST, "--env-name", "sim-a"])
    assert e.value.code == 1 and "VALIDATION FAILED" in capsys.readouterr().out
    assert sent == [] and runs_log() == ""


class TestSend:
    @pytest.fixture
    def exporters(self, monkeypatch):
        FakeExporter.instances = []
        monkeypatch.setattr(cli, "OTLPSpanExporter", FakeExporter)
        monkeypatch.setattr(cli, "OTLPLogExporter", FakeExporter)
        cli.generate(parse_utc("2025-01-06T12:00Z"), parse_utc("2025-01-06T13:00Z"), 100, 1)
        return FakeExporter.instances

    def test_spans_and_logs_go_to_the_configured_endpoint_with_the_key(self, exporters, monkeypatch):
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://api.eu1.honeycomb.io")
        cli.send("key-1")
        spans_exp, logs_exp = exporters
        assert spans_exp.endpoint == "https://api.eu1.honeycomb.io/v1/traces"
        assert logs_exp.endpoint == "https://api.eu1.honeycomb.io/v1/logs"
        assert spans_exp.headers == logs_exp.headers == {"x-honeycomb-team": "key-1"}
        assert sum(map(len, spans_exp.batches)) == len(cli.SPANS.get_finished_spans())
        assert sum(map(len, logs_exp.batches)) == len(cli.LOGS.get_finished_logs())
        assert max(map(len, spans_exp.batches)) <= 500

    def test_a_rejected_batch_stops_the_run_before_runs_log_is_written(self, monkeypatch):
        monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "key-1")
        monkeypatch.setattr(cli, "OTLPSpanExporter", lambda endpoint, headers: FakeExporter(endpoint, headers, result="FAILURE"))
        monkeypatch.setattr(cli, "OTLPLogExporter", FakeExporter)
        with pytest.raises(SystemExit, match="did not accept"):
            cli.main([*PAST, "--env-name", "sim-a"])
        assert runs_log() == ""


def test_backfill_sends_one_run_per_day_and_skips_days_already_in_runs_log(sent, monkeypatch):
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "key-1")
    day1 = ["--start", "2025-01-06T05:00Z", "--env-name", "sim-a", "--per-day", "60"]
    backfill.main([*day1, "--days", "2"])
    assert len(sent) == 2 and len(runs_log().splitlines()) == 2
    backfill.main([*day1, "--days", "3"])  # days 1 and 2 are done; only day 3 is sent
    lines = runs_log().splitlines()
    assert len(sent) == 3 and len(lines) == 3
    assert "window=2025-01-08T05:00:00Z..2025-01-09T05:00:00Z" in lines[2]


def test_backfill_draws_a_fresh_seed_per_day_unless_one_is_given(sent, monkeypatch):
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "key-1")
    day1 = ["--start", "2025-01-06T05:00Z", "--env-name", "sim-a", "--per-day", "60", "--days", "2"]
    backfill.main(day1)
    seeds = [re.search(r"seed=(\d+)$", l).group(1) for l in runs_log().splitlines()]
    assert len(set(seeds)) == 2
    backfill.main([*day1[:-1], "3", "--seed", "100"])   # day 3 only: seed + 2
    assert runs_log().splitlines()[2].endswith(" seed=102")
