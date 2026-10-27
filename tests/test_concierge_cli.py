"""The concierge command line: the guards that keep simulated data out of the wrong place, and the runs.log record."""
import re
import time

import pytest

from common import runlog
from common.timeutil import MIN, fmt_utc, parse_utc
from concierge import backfill, cli

PAST = ["--start", "2025-01-06T12:00Z", "--hours", "1", "--per-day", "100", "--max-age-days", "99999"]


def sim(monkeypatch, name="sim-a", key="key-1"):
    """The key and the name of the environment it belongs to, as .env holds them."""
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", key)
    monkeypatch.setenv("SIM_HONEYCOMB_ENV_NAME", name)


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
    day = ["--start", "2026-09-22T04:00Z", "--hours", "24", "--per-day", "30", "--max-age-days", "99999", "--dry-run"]
    n = cli.main([*day, "--story"])
    out = capsys.readouterr().out
    assert 5 <= n[3] <= 8 and "conversations with a runaway valuation turn (context limit 200,000 tokens)" in out and out.count("specialist ContextWindowExceededError") == n[3]
    assert cli.main(day)[3] == 0 and "runaway" not in capsys.readouterr().out
    # --runaway starts them in any window, here far from the story dates, at 6/24 of the per-day count
    n = cli.main([*PAST[:2], "--hours", "6", "--per-day", "30", "--max-age-days", "99999", "--runaway", "16-16", "--dry-run"])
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


@pytest.mark.parametrize("key,name,args,message", [
    ("k", None, [], "SIM_HONEYCOMB_ENV_NAME"),                       # the environment is not named next to the key
    ("k", None, ["--env-name", "sim"], "SIM_HONEYCOMB_ENV_NAME"),    # --env-name alone does not name it
    (None, "sim", [], "SIM_HONEYCOMB_API_KEY"),                      # no key
    ("k", "sim", ["--env-name", "other"], "is not SIM_HONEYCOMB_ENV_NAME=sim"),   # --env-name may only repeat the name
    ("k", "trading-system-app", [], "trading-system-app"),
    ("k", "Trading-System-App", [], "trading-system-app"),           # another capitalisation is the same environment
    ("k", "sim", ["--env-name", "Trading-System-App"], "is not SIM_HONEYCOMB_ENV_NAME=sim"),
])
def test_sending_is_refused_without_a_key_and_an_environment_name_or_with_the_real_app(sent, monkeypatch, key, name, args, message):
    if key:
        monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", key)
    if name:
        monkeypatch.setenv("SIM_HONEYCOMB_ENV_NAME", name)
    with pytest.raises(SystemExit, match=message):
        cli.main([*PAST, *args])
    assert sent == [] and runs_log() == ""


def test_the_environment_name_is_compared_without_regard_to_case(sent, monkeypatch):
    sim(monkeypatch, "Sim-A")
    cli.main([*PAST, "--env-name", "SIM-a"])
    assert "env=sim-a " in runs_log()
    sim(monkeypatch, "SIM-A")   # the same environment under another spelling: the overlap guard still sees the run
    with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
        cli.main(PAST)


def test_a_send_is_recorded_and_the_same_window_cannot_be_sent_twice(sent, monkeypatch):
    sim(monkeypatch, "sim-a")
    cli.main(PAST)
    assert sent == ["key-1"]
    (line,) = runs_log().splitlines()
    assert " concierge-sim " in line and "env=sim-a " in line and "status=" not in line
    assert "window=2025-01-06T12:00:00Z..2025-01-06T13:00:00Z" in line

    with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
        cli.main(PAST)
    # a different environment is empty, and the next hour in the same environment is free
    sim(monkeypatch, "sim-b")
    cli.main(PAST)
    sim(monkeypatch, "sim-a")
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--max-age-days", "99999"])
    assert len(sent) == 3 and len(runs_log().splitlines()) == 3


def test_a_dry_run_warns_about_an_overlap_with_runs_log_and_stays_quiet_about_a_free_window(sent, monkeypatch, capsys):
    sim(monkeypatch, "sim-a")
    cli.main(PAST)
    capsys.readouterr()
    cli.main([*PAST, "--dry-run"])
    out = capsys.readouterr().out
    assert "WARNING: the window overlaps a run already in runs.log for env sim-a: 2025-01-06T12:00:00Z..2025-01-06T13:00:00Z" in out
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--max-age-days", "99999", "--dry-run"])
    assert "WARNING" not in capsys.readouterr().out
    # a dry run needs no key: --env-name alone names the environment to check
    monkeypatch.delenv("SIM_HONEYCOMB_API_KEY"); monkeypatch.delenv("SIM_HONEYCOMB_ENV_NAME")
    cli.main([*PAST, "--env-name", "SIM-A", "--dry-run"])
    assert "WARNING: the window overlaps" in capsys.readouterr().out
    cli.main([*PAST, "--dry-run"])
    out = capsys.readouterr().out
    assert "WARNING" not in out and "No overlap check: no environment name" in out


def test_a_window_older_than_the_age_limit_is_refused_and_one_inside_it_is_not(sent):
    day = 24 * 60 * MIN
    def args(days_ago, *more):
        return ["--start", fmt_utc(time.time_ns() - days_ago * day), "--hours", "1", "--per-day", "20", "--dry-run", *more]
    cli.main(args(29))
    with pytest.raises(SystemExit, match="more than 30 days ago"):
        cli.main(args(31))
    cli.main(args(31, "--max-age-days", "40"))
    with pytest.raises(SystemExit, match="more than 40 days ago"):
        cli.main(args(41, "--max-age-days", "40"))


def test_the_seed_is_random_per_run_printed_and_recorded_and_a_given_seed_reproduces_a_run(sent, monkeypatch, capsys):
    sim(monkeypatch)
    seeds = []
    for _ in range(2):
        cli.main([*PAST, "--dry-run"])
        seeds.append(re.search(r"seed (\d+)", capsys.readouterr().out).group(1))
    assert seeds[0] != seeds[1]
    n = [cli.main([*PAST, "--seed", "7", "--dry-run"]) for _ in range(2)]
    assert n[0] == n[1] and "seed 7" in capsys.readouterr().out
    cli.main(PAST)
    (line,) = runs_log().splitlines()
    assert re.search(r" seed=\d+ ", line)
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--max-age-days", "99999", "--seed", "42"])
    assert " seed=42 " in runs_log().splitlines()[1]


def test_the_runs_log_line_holds_every_option_that_made_the_data(sent, monkeypatch):
    sim(monkeypatch)
    cli.main([*PAST, "--seed", "5", "--customer-seed", "9", "--customers", "40", "--per-day", "75.5", "--story", "--runaway", "2-3"])
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--max-age-days", "99999", "--seed", "6", "--per-day", "50"])
    first, second = runs_log().splitlines()
    assert first.endswith("seed=5 customer_seed=9 customers=40 per_day=75.5 story=yes runaway=2-3")
    assert second.endswith("seed=6 customer_seed=6 customers=300 per_day=50 story=no runaway=no")   # no --customer-seed: the pool follows the seed
    assert runlog.find_overlap("sim-a", parse_utc("2025-01-06T12:30Z"), parse_utc("2025-01-06T12:40Z")) == "2025-01-06T12:00:00Z..2025-01-06T13:00:00Z"


def test_a_failed_validation_sends_and_records_nothing(sent, monkeypatch, capsys):
    sim(monkeypatch)
    monkeypatch.setattr(cli, "validate", lambda *a: ["R2 something is wrong"])
    with pytest.raises(SystemExit) as e:
        cli.main(PAST)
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

    @pytest.fixture
    def failing(self, monkeypatch):
        """Which exporter rejects its batches: 'spans' or 'logs'. The other one accepts everything."""
        sim(monkeypatch)
        def use(which):
            ok = lambda endpoint, headers: FakeExporter(endpoint, headers)
            bad = lambda endpoint, headers: FakeExporter(endpoint, headers, result="FAILURE")
            monkeypatch.setattr(cli, "OTLPSpanExporter", bad if which == "spans" else ok)
            monkeypatch.setattr(cli, "OTLPLogExporter", bad if which == "logs" else ok)
        return use

    def test_a_rejected_first_batch_leaves_a_failed_line_that_still_blocks_the_window(self, failing):
        failing("spans")
        with pytest.raises(SystemExit, match="did not accept every batch"):
            cli.main([*PAST, "--seed", "1"])
        (line,) = runs_log().splitlines()
        assert "env=sim-a " in line and "window=2025-01-06T12:00:00Z..2025-01-06T13:00:00Z" in line
        assert re.search(r" status=failed batches=0/\d+$", line)
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            cli.main([*PAST, "--seed", "1"])

    def test_a_send_that_stops_half_way_is_partial_and_blocks_the_window(self, failing):
        failing("logs")   # every span batch went out; the first log batch is rejected
        with pytest.raises(SystemExit, match="runs.log marks the window partial"):
            cli.main([*PAST, "--seed", "1"])
        (line,) = runs_log().splitlines()
        accepted, total = map(int, re.search(r" status=partial batches=(\d+)/(\d+)$", line).groups())
        assert 0 < accepted < total
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            cli.main([*PAST, "--seed", "1"])

    def test_a_send_that_never_finishes_leaves_its_pending_line_that_blocks_the_window(self, sent, monkeypatch):
        sim(monkeypatch)
        def killed(key):
            assert runs_log().rstrip().endswith(" status=pending")   # written before the first batch goes out
            raise KeyboardInterrupt
        monkeypatch.setattr(cli, "send", killed)
        with pytest.raises(KeyboardInterrupt):
            cli.main(PAST)
        (line,) = runs_log().splitlines()
        assert line.endswith(" status=pending")
        with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
            cli.main(PAST)

    def test_nothing_is_sent_after_a_rejected_batch(self, failing, monkeypatch):
        failing("spans")
        FakeExporter.instances = []
        with pytest.raises(SystemExit):
            cli.main([*PAST, "--seed", "1"])
        assert [len(e.batches) for e in FakeExporter.instances] == [1, 0]   # one rejected span batch, no log batch


def test_backfill_sends_one_run_per_day_and_skips_days_already_in_runs_log(sent, monkeypatch):
    sim(monkeypatch)
    day1 = ["--start", "2025-01-06T05:00Z", "--max-age-days", "99999", "--per-day", "60"]
    backfill.main([*day1, "--days", "2"])
    assert len(sent) == 2 and len(runs_log().splitlines()) == 2
    backfill.main([*day1, "--days", "3"])  # days 1 and 2 are done; only day 3 is sent
    lines = runs_log().splitlines()
    assert len(sent) == 3 and len(lines) == 3
    assert "window=2025-01-08T05:00:00Z..2025-01-09T05:00:00Z" in lines[2]


def test_backfill_draws_a_fresh_seed_per_day_unless_one_is_given(sent, monkeypatch):
    sim(monkeypatch)
    day1 = ["--start", "2025-01-06T05:00Z", "--max-age-days", "99999", "--per-day", "60", "--days", "2"]
    backfill.main(day1)
    seeds = [re.search(r" seed=(\d+) ", l).group(1) for l in runs_log().splitlines()]
    assert len(set(seeds)) == 2
    backfill.main([*day1[:-1], "3", "--seed", "100"])   # day 3 only: seed + 2
    assert " seed=102 " in runs_log().splitlines()[2]
