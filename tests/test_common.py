"""Shared helpers: time parsing, .env loading, endpoint, and runs.log."""
import os
import re
import time

import pytest

from common import env, runlog
from common.timeutil import MIN, fmt_utc, parse_utc


class TestTime:
    def test_known_instant(self):
        # 1792033200 is `date -u -d 2026-10-15T03:00Z +%s`
        assert parse_utc("2026-10-15T03:00Z") == 1792033200 * 10**9

    def test_zone_forms_agree_and_offsets_shift(self):
        z = parse_utc("2026-10-15T03:00Z")
        assert parse_utc("2026-10-15T03:00:00+00:00") == z
        assert parse_utc("2026-10-15T03:00") == z  # no zone means UTC
        assert parse_utc("2026-10-15T03:00+02:00") == z - 120 * MIN

    def test_a_time_without_a_zone_is_utc_whatever_the_local_zone(self):
        old = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        try:
            assert parse_utc("2026-10-15T03:00") == 1792033200 * 10**9
        finally:
            os.environ.pop("TZ") if old is None else os.environ.__setitem__("TZ", old)
            time.tzset()

    def test_round_trip(self):
        assert fmt_utc(parse_utc("2026-10-15T03:00Z")) == "2026-10-15T03:00:00Z"
        assert fmt_utc(parse_utc("2026-10-15T03:00:07Z") + 400_000_000) == "2026-10-15T03:00:07Z"  # sub-second part is dropped


class TestEnv:
    def test_load_env_reads_values_skips_comments_and_keeps_existing(self, tmp_path, monkeypatch):
        f = tmp_path / ".env"
        f.write_text('# comment\nA_NEW="quoted"\nB_NEW=a=b\n\nA_EXISTING=from-file\nnot a setting\n')
        monkeypatch.setenv("A_EXISTING", "from-shell")
        monkeypatch.delenv("A_NEW", raising=False)
        monkeypatch.delenv("B_NEW", raising=False)
        env.load_env(f)
        assert os.environ["A_NEW"] == "quoted"
        assert os.environ["B_NEW"] == "a=b"  # only the first = splits
        assert os.environ["A_EXISTING"] == "from-shell"
        monkeypatch.delenv("A_NEW"); monkeypatch.delenv("B_NEW")

    def test_an_empty_variable_does_not_hide_the_env_file_value(self, tmp_path, monkeypatch):
        f = tmp_path / ".env"
        f.write_text("EMPTY_ONE=from-file\nSET_ONE=from-file\n")
        monkeypatch.setenv("EMPTY_ONE", "")
        monkeypatch.setenv("SET_ONE", "from-shell")
        env.load_env(f)
        assert os.environ["EMPTY_ONE"] == "from-file" and os.environ["SET_ONE"] == "from-shell"

    def test_missing_env_file_is_fine(self):
        env.load_env()  # conftest points ENV_FILE at a file that does not exist

    def test_otlp_url(self, monkeypatch):
        assert env.otlp_url("traces") == "https://api.honeycomb.io/v1/traces"
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://api.eu1.honeycomb.io/")
        assert env.otlp_url("logs") == "https://api.eu1.honeycomb.io/v1/logs"
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")  # an empty value in .env falls back to the default
        assert env.otlp_url("logs") == "https://api.honeycomb.io/v1/logs"

    def test_require_key_names_the_variable_only(self, monkeypatch):
        with pytest.raises(SystemExit, match="SIM_HONEYCOMB_API_KEY"):
            env.require_key("SIM_HONEYCOMB_API_KEY")
        monkeypatch.setenv("SIM_HONEYCOMB_API_KEY", "s3cret")
        assert env.require_key("SIM_HONEYCOMB_API_KEY") == "s3cret"


class TestRunLog:
    A, B = parse_utc("2026-10-13T13:00Z"), parse_utc("2026-10-13T21:00Z")

    def write(self, *lines):
        runlog.RUNS_LOG.write_text("\n".join(lines) + "\n")

    def test_build_id_format(self):
        assert re.fullmatch(r"build-\d{8}T\d{6}Z-[0-9a-f]{6}", runlog.new_build_id())
        assert runlog.new_build_id() != runlog.new_build_id()

    def test_log_run_appends_without_touching_earlier_lines(self):
        self.write("old line")
        runlog.log_run("baseline", "build_id=x")
        first, second = runlog.RUNS_LOG.read_text().splitlines()
        assert first == "old line"
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ baseline build_id=x", second)

    @pytest.mark.parametrize("start,end,overlaps", [
        ("2026-10-13T14:00Z", "2026-10-13T15:00Z", True),    # inside
        ("2026-10-13T12:00Z", "2026-10-13T13:30Z", True),    # overlaps the start
        ("2026-10-13T20:00Z", "2026-10-13T22:00Z", True),    # overlaps the end
        ("2026-10-13T00:00Z", "2026-10-14T00:00Z", True),    # contains it
        ("2026-10-13T11:00Z", "2026-10-13T13:00Z", False),   # ends exactly where the run starts
        ("2026-10-13T21:00Z", "2026-10-13T22:00Z", False),   # starts exactly where the run ends
        ("2026-10-12T00:00Z", "2026-10-12T08:00Z", False),
    ])
    def test_find_overlap_boundaries(self, start, end, overlaps):
        self.write("2026-10-16T20:20:10Z concierge-sim build_id=r env=sim conversations=1 spans=1 "
                   "window=2026-10-13T13:00:00Z..2026-10-13T21:00:00Z")
        found = runlog.find_overlap("sim", parse_utc(start), parse_utc(end))
        assert (found == "2026-10-13T13:00:00Z..2026-10-13T21:00:00Z") if overlaps else found is None

    def test_find_overlap_reads_lines_with_and_without_a_seed(self):
        self.write("t concierge-sim build_id=r env=sim conversations=1 spans=1 window=2026-10-13T13:00:00Z..2026-10-13T21:00:00Z seed=482913377")
        assert runlog.find_overlap("sim", self.A, self.B) == "2026-10-13T13:00:00Z..2026-10-13T21:00:00Z"

    def test_other_environments_and_name_prefixes_do_not_count(self):
        w = "window=2026-10-13T13:00:00Z..2026-10-13T21:00:00Z"
        self.write(f"t concierge-sim build_id=r env=sim-other conversations=1 {w}",
                   f"t concierge build_id=r {w}",           # an old line with no env
                   "t legacy v4 window-not-set (no build.id)")
        assert runlog.find_overlap("sim", self.A, self.B) is None
        assert runlog.find_overlap("sim-other", self.A, self.B) is not None

    def test_a_reset_environment_has_no_earlier_runs_but_keeps_later_ones(self):
        w = "window=2026-10-13T13:00:00Z..2026-10-13T21:00:00Z"
        self.write(f"t concierge-sim build_id=r env=sim conversations=1 {w}", f"t concierge-sim build_id=o env=other conversations=1 {w}")
        runlog.reset_env("sim")
        assert runlog.find_overlap("sim", self.A, self.B) is None           # sim was deleted and created again
        assert runlog.find_overlap("other", self.A, self.B) is not None     # another environment is untouched
        runlog.log_run("concierge-sim", f"build_id=n env=sim conversations=1 {w}")
        assert runlog.find_overlap("sim", self.A, self.B) is not None       # a run after the reset counts again

    def test_no_log_file(self):
        assert runlog.find_overlap("sim", self.A, self.B) is None
