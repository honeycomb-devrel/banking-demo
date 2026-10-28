"""The concierge command line: the guards that keep simulated data out of the wrong place, and the runs.log record."""
import re
import time

import pytest

from common import runlog
from common.timeutil import MIN, fmt_utc, parse_utc
from concierge import backfill, beats, cli
from concierge.customers import MAX_CUSTOMERS

PAST = ["--start", "2025-01-06T12:00Z", "--hours", "1", "--per-day", "100", "--max-age-days", "99999", "--no-stories"]   # the guards do not care about stories


def sim(monkeypatch, name="sim-a"):
    """The key of environment `name` (see honeycomb_auth in conftest.py), as .env holds it."""
    monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", f"{name}:key-1")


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


def test_every_run_has_runaway_conversations_with_or_without_story_on_any_date_and_runaway_overrides_the_rate(sent, capsys):
    """Runaway valuation turns are part of the baseline: 5-8 per 24 h in any window, also in 2025, far from every story date."""
    for start in ("2026-09-22T04:00Z", "2025-01-06T04:00Z"):
        day = ["--start", start, "--hours", "24", "--per-day", "30", "--max-age-days", "99999", "--dry-run"]
        for extra in (["--no-stories"], []):                                    # no story, and every story at random times
            n = cli.main([*day, *extra])
            out = capsys.readouterr().out
            assert 5 <= n[3] <= 8 and "conversations with a runaway valuation turn (context limit 200,000 tokens)" in out
            assert out.count("specialist ContextWindowExceededError") == n[3]
    # --runaway replaces the rate: 6 h get a quarter of the per-day count, and 0-0 switches them off
    six = [*PAST[:2], "--hours", "6", "--per-day", "30", "--max-age-days", "99999", "--dry-run"]
    assert cli.main([*six, "--runaway", "16-16"])[3] == 4
    assert cli.main([*six, "--runaway", "0-0"])[3] == 0 and "runaway valuation turn" not in capsys.readouterr().out.split("conversations per day")[-1]


def test_a_run_of_six_hours_has_runaway_conversations_on_most_seeds(sent):
    """The window of a live send: a quarter of the daily 5-8 is 1-2 conversations, so a plain 6 h run is never without them."""
    for seed in range(5):
        assert cli.main(["--start", "2026-10-27T11:00Z", "--hours", "6", "--per-day", "250", "--max-age-days", "99999", "--seed", str(seed), "--dry-run"])[3] >= 1


def run_dry(capsys, start, hours, *more, per_day=900):
    capsys.readouterr()
    cli.main(["--start", start, "--hours", str(hours), "--per-day", str(per_day), "--seed", "3", "--max-age-days", "99999", "--dry-run", *more])
    return capsys.readouterr().out


def share429(out):
    outcomes = eval(re.search(r"turn outcomes: (\{.*\})", out).group(1))
    return outcomes.get("provider_429_retry", 0) / sum(outcomes.values())


def test_a_story_at_a_chosen_time_plays_on_any_date_inside_its_own_window_only(sent, capsys):
    """NAME@TIME begins the story at TIME. Rate-limit story: 4 h with 10x the 429 weight (about 24 % of turns instead of 3 %)."""
    for day in ("2020-03-02", "2025-01-06", "2026-10-20"):
        plain = run_dry(capsys, f"{day}T14:00Z", 4, "--no-stories")
        played = run_dry(capsys, f"{day}T14:00Z", 4, "--story", f"rate-limit-afternoon@{day}T14:00Z")
        assert f"rate-limit-afternoon begins {day}T14:00:00Z, runs 4 h" in played and "begins" not in plain
        assert share429(plain) < .08 and share429(played) > .15, (day, share429(plain), share429(played))
    # at a time after the window it has no effect and says so; with half the window inside it, only that half is affected
    assert "outside this window: no effect" in run_dry(capsys, "2025-01-06T08:00Z", 1, "--story", "rate-limit-afternoon@2025-02-01T00:00Z")
    assert share429(run_dry(capsys, "2025-01-06T14:00Z", 4, "--story", "rate-limit-afternoon@2025-01-06T16:00Z")) < share429(played)


def test_by_default_every_story_plays_at_random_times_and_the_story_seed_decides_when(sent, capsys):
    out = run_dry(capsys, "2025-01-06T00:00Z", 24, "--story-seed", "5", per_day=20)
    assert "stories: all  story seed 5" in out
    same = run_dry(capsys, "2025-01-06T00:00Z", 24, "--story-seed", "5", per_day=20)
    other = run_dry(capsys, "2025-01-06T00:00Z", 24, "--story-seed", "6", per_day=20)
    begins = lambda o: re.findall(r"^  (\S+) begins (\S+)", o, re.M)
    assert begins(out) == begins(same) and begins(out)
    assert begins(out) != begins(other)
    assert not re.search(r"stories: none", out)
    assert "story seed" in run_dry(capsys, "2025-01-06T00:00Z", 1, per_day=20)                    # without a seed a fresh one is drawn and printed


def test_only_the_stories_named_play_and_no_stories_plays_none_and_the_two_options_exclude_each_other(sent, capsys):
    out = run_dry(capsys, "2025-01-06T00:00Z", 24, "--story", "market-sell-off", "--story-seed", "2", per_day=20)
    names = {n for n, _ in re.findall(r"^  (\S+) begins (\S+)", out, re.M)}
    assert names <= {"market-sell-off"} and "stories: market-sell-off" in out
    assert "stories: none" in run_dry(capsys, "2025-01-06T00:00Z", 6, "--no-stories", per_day=20)
    with pytest.raises(SystemExit):
        cli.main([*PAST, "--no-stories", "--story", "market-sell-off", "--dry-run"])


def test_a_showcase_plays_every_story_once_in_dense_even_traffic_and_every_story_leaves_its_mark(sent, capsys):
    out = run_dry(capsys, "2025-01-06T00:00Z", 6, "--showcase", "--story-seed", "4", "--showcase-rate", "100")
    n = len(beats.STORIES)
    assert f"showcase: {n} stories one after another, story seed 4" in out and "validation passed" in out
    assert len(re.findall(r"^  \S+ begins .*\(instead of", out, re.M)) == n
    convs = int(re.search(r"conversations: (\d+)", out).group(1))
    assert 450 < convs < 700                                                      # 100 an hour for the usable 5 h 40 min, plus the market-sell-off's extra
    outcomes = eval(re.search(r"turn outcomes: (\{.*\})", out).group(1))
    assert {"provider_429_retry", "tool_timeout_recovered", "abandoned", "agent_bug", "context_overflow"} <= set(outcomes)   # the stories and the runaway pick all show
    for bad in (["--no-stories"], ["--story", "market-sell-off@2025-01-06T01:00Z"]):
        with pytest.raises(SystemExit):
            cli.main([*PAST[:-1], "--showcase", *bad, "--dry-run"])
    assert "showcase: 1 stories" in run_dry(capsys, "2025-01-06T00:00Z", 2, "--showcase", "--story", "market-sell-off", per_day=1)


def test_an_unknown_story_is_refused_with_the_list_and_list_stories_prints_them(sent, capsys):
    with pytest.raises(SystemExit, match="Unknown story 'nope'. Known stories: rate-limit-afternoon"):
        cli.main([*PAST[:-1], "--story", "nope", "--dry-run"])
    cli.main(["--list-stories"])
    out = capsys.readouterr().out
    assert all(name in out for name in ("rate-limit-afternoon", "portfolio-specialist-totals-bug", "app-hangs-on-send")) and "per 7 days" in out


def test_the_hang_story_hits_the_newest_release_at_the_time_it_begins(sent):
    from concierge import beats
    from common.timeutil import parse_utc
    assert beats.play("app-hangs-on-send", parse_utc("2026-10-20T00:00Z"))[0].version == "0.2.0-demo"
    assert beats.play("app-hangs-on-send", parse_utc("2026-10-01T00:00Z"))[0].version == "0.1.0-demo"
    assert beats.play("app-hangs-on-send", parse_utc("2025-01-06T00:00Z"))[0].version == "0.0.9-demo"


def test_start_is_required():
    with pytest.raises(SystemExit) as e:
        cli.main(["--dry-run"])
    assert e.value.code == 2


def test_more_customers_than_names_are_refused_before_anything_is_built(sent):
    top = MAX_CUSTOMERS
    cli.main([*PAST, "--customers", str(top), "--dry-run"])
    with pytest.raises(SystemExit, match=f"{top + 1} is more than the {top} different customer names"):
        cli.main([*PAST, "--customers", str(top + 1), "--dry-run"])


def test_customers_that_cannot_take_the_day_under_the_ceiling_are_refused(sent):
    day = [*PAST, "--hours", "24", "--per-day", "100", "--customers", "20", "--dry-run"]   # about 100 conversations
    cli.main([*day, "--max-per-customer", "50"])
    with pytest.raises(SystemExit, match=r"do not fit 20 customers at 2 a day at most. Use at least \d+ customers"):
        cli.main([*day, "--max-per-customer", "2"])


def test_a_window_that_ends_less_than_an_hour_ago_is_refused(sent):
    recent = fmt_utc(time.time_ns() - 90 * MIN)  # a 1 h window starting 90 min ago ends 30 min ago
    with pytest.raises(SystemExit, match="less than 1 h"):
        cli.main(["--start", recent, "--hours", "1", "--dry-run"])
    just_ok = fmt_utc(time.time_ns() - 130 * MIN)
    cli.main(["--start", just_ok, "--hours", "1", "--dry-run"])


@pytest.mark.parametrize("key,args,message", [
    (None, [], "SIM_HONEYCOMB_API_KEY"),                                 # no key
    ("not-a-known-key", [], "Could not ask Honeycomb"),                  # Honeycomb does not know the key
    ("sim:k", ["--env-name", "other"], "is not the environment of SIM_HONEYCOMB_API_KEY"),   # --env-name may only repeat what the key says
    ("sim:k", ["--env-name", "Trading-System-App"], "is not the environment of SIM_HONEYCOMB_API_KEY"),
    ("trading-system-app:k", [], "Never send simulated data to trading-system-app"),
    ("Trading-System-App:k", [], "Never send simulated data to trading-system-app"),   # another capitalisation is the same environment
    ("trading-system-app:k", ["--env-name", "sim"], "is not the environment"),   # a typed name cannot hide where the key sends
])
def test_sending_is_refused_without_a_known_key_or_when_the_key_belongs_to_the_real_app(sent, monkeypatch, key, args, message):
    if key:
        monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", key)
    with pytest.raises(SystemExit, match=message):
        cli.main([*PAST, *args])
    assert sent == [] and runs_log() == ""


def test_the_environment_comes_from_the_key_in_lower_case_and_env_name_may_repeat_it(sent, monkeypatch):
    sim(monkeypatch, "Sim-A")
    cli.main([*PAST, "--env-name", "SIM-a"])
    assert "env=sim-a " in runs_log()
    sim(monkeypatch, "SIM-A")   # the same environment under another spelling: the overlap guard still sees the run
    with pytest.raises(SystemExit, match="overlaps a run already in runs.log"):
        cli.main(PAST)


def test_a_send_is_recorded_and_the_same_window_cannot_be_sent_twice(sent, monkeypatch):
    sim(monkeypatch, "sim-a")
    cli.main(PAST)
    assert sent == ["sim-a:key-1"]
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
    monkeypatch.delenv("SIM_HONEYCOMB_API_KEY")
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
    cli.main([*PAST[:-1], "--seed", "5", "--customer-seed", "9", "--customers", "40", "--per-day", "75.5", "--story", "rate-limit-afternoon@2025-01-06T12:00Z", "--story", "market-sell-off@2025-01-06T12:30Z", "--story-seed", "8", "--runaway", "2-3"])
    cli.main(["--start", "2025-01-06T13:00Z", "--hours", "1", "--max-age-days", "99999", "--seed", "6", "--per-day", "50", "--story-seed", "9"])
    first, second = runs_log().splitlines()
    assert first.endswith("seed=5 customer_seed=9 customers=40 max_per_customer=25 per_day=75.5 story=rate-limit-afternoon@2025-01-06T12:00Z,market-sell-off@2025-01-06T12:30Z story_seed=8 runaway=2-3")
    assert second.endswith("seed=6 customer_seed=6 customers=300 max_per_customer=25 per_day=50 story=all story_seed=9 runaway=default")   # no --customer-seed: the pool follows the seed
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
