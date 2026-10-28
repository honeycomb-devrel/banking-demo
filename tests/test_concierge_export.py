"""--export: the OTLP JSONL files for the takeout-telemetry replayer (issue #36)."""
import datetime as dt, json, re
from collections import Counter

import pytest
import yaml

from common import runlog
from common.timeutil import fmt_utc, parse_utc
from concierge import beats, cli, export
from concierge.runtime import LOGS, SPANS

EVENT_TIME_KEYS = ("startTimeUnixNano", "endTimeUnixNano", "timeUnixNano", "observedTimeUnixNano")
TIME = re.compile(r'"(?:' + "|".join(EVENT_TIME_KEYS) + r')":"(\d+)"')


START = "2026-10-13T04:00Z"   # any date will do: the replayer re-dates the file; the date and hour only decide how busy each hour is (US Eastern clock)


def run_export(tmp_path, *more, name="out", rate="30", hours="1", seed="5"):
    """Run an export into tmp_path/name and return the directory of the shape it wrote."""
    cli.main(["--start", START, "--showcase", "--hours", hours, "--showcase-rate", rate, "--seed", seed, "--story-seed", "3", "--export", str(tmp_path / name), *more])
    (d,) = (tmp_path / name).iterdir()
    return d


def lines(d, name):
    return (d / name).read_text().splitlines()


def spans_of(line):
    return [sp for res in json.loads(line)["resourceSpans"] for scope in res["scopeSpans"] for sp in scope["spans"]]


def records_of(line):
    return [r for res in json.loads(line)["resourceLogs"] for scope in res["scopeLogs"] for r in scope["logRecords"]]


def shape(d):
    return yaml.safe_load((d / "shapes.yaml").read_text())["replay-shape"]


def runs_log():
    return runlog.RUNS_LOG.read_text() if runlog.RUNS_LOG.exists() else ""


def test_spans_and_logs_are_hex_ids_quoted_nanoseconds_one_request_per_line_with_service_name_and_build_id(tmp_path):
    d = run_export(tmp_path)
    for name in ("traces.jsonl", "logs.jsonl"):
        text = (d / name).read_text()
        assert not re.search(r'"(?:' + "|".join(EVENT_TIME_KEYS) + r')":\d', text)       # a bare number is never shifted by the replayer
        assert not re.search(r'"(?:traceId|spanId|parentSpanId)":"(?![0-9a-f]+")', text)  # lower case hex, not base64
    assert all(list(json.loads(l)) == ["resourceSpans"] for l in lines(d, "traces.jsonl"))   # one OTLP request body per line
    assert all(list(json.loads(l)) == ["resourceLogs"] for l in lines(d, "logs.jsonl"))
    # round trip: every span is in the file with the ids and nanoseconds it had
    want = {(f"{s.context.trace_id:032x}", f"{s.context.span_id:016x}"): s for s in SPANS.get_finished_spans()}
    got = {(sp["traceId"], sp["spanId"]): sp for l in lines(d, "traces.jsonl") for sp in spans_of(l)}
    assert got.keys() == want.keys()
    for key, sp in got.items():
        s = want[key]
        assert (sp["startTimeUnixNano"], sp["endTimeUnixNano"]) == (str(s.start_time), str(s.end_time))
        assert sp.get("parentSpanId") == (f"{s.parent.span_id:016x}" if s.parent else None)
    recs = [r for l in lines(d, "logs.jsonl") for r in records_of(l)]
    sent = [(r.log_record.trace_id, r.log_record.timestamp) for r in LOGS.get_finished_logs()]
    assert sorted((int(r.get("traceId", "0"), 16), int(r["timeUnixNano"])) for r in recs) == sorted(sent) and all(t > 0 for _, t in sent)
    # every resource has service.name; the build id has its export name, one value for the whole export
    builds = set()
    for name, top in (("traces.jsonl", "resourceSpans"), ("logs.jsonl", "resourceLogs")):
        for l in lines(d, name):
            for res in json.loads(l)[top]:
                attrs = {a["key"]: a["value"].get("stringValue") for a in res["resource"]["attributes"]}
                assert attrs["service.name"] and "run.id" not in attrs
                builds.add(attrs["build.id"])
    assert builds == {shape(d)["provenance"]["build-id"]}


def recount(d):
    """What the takeout packer recomputes from the files: events, services and the time range."""
    events, services, times = Counter(), set(), []
    for name, top, inner, rows in (("traces.jsonl", "resourceSpans", "scopeSpans", "spans"), ("logs.jsonl", "resourceLogs", "scopeLogs", "logRecords")):
        for l in lines(d, name):
            for res in json.loads(l)[top]:
                services |= {a["value"]["stringValue"] for a in res["resource"]["attributes"] if a["key"] == "service.name"}
                events[name] += sum(len(sc[rows]) for sc in res[inner])
            times += [int(x) for x in TIME.findall(l) if int(x) > 0]
    return events, services, min(times), max(times)


def test_shapes_yaml_has_the_computed_fields_of_the_files_and_prose_that_needs_no_review(tmp_path):
    d = run_export(tmp_path)
    s, (events, services, lo, hi) = shape(d), recount(d)
    assert (s["start-time"], s["end-time"]) == (fmt_utc(lo), fmt_utc(hi))
    assert s["duration"] == f"{max(1, round((hi - lo) / 60e9))}m"
    assert s["event-breakdown"] == {"trace-spans": events["traces.jsonl"], "log-records": events["logs.jsonl"], "metric-datapoints": 0}
    assert s["total-events"] == events["traces.jsonl"] + events["logs.jsonl"] > 0
    assert s["signals"] == ["traces", "logs"] and s["services"] == sorted(services) and "concierge-api" in services
    assert s["files"] == [{"name": "traces.jsonl", "signal": "traces"}, {"name": "logs.jsonl", "signal": "logs"}]
    assert "TODO" not in (d / "shapes.yaml").read_text() and s["available"] is True
    assert s["name"] == "concierge-all-stories-1h" and all(s[f].strip() for f in ("title", "source-environment", "purpose", "description")) and s["purpose"] != s["description"]
    assert all(name in s["description"] for name in beats.STORIES)                      # the description lists the stories of the file
    p = s["provenance"]
    assert p["tool"] == "python3 -m concierge --export" and (p["seed"], p["story-seed"], p["customer-seed"]) == (5, 3, 5)
    assert p["options"]["showcase"] is True and p["options"]["hours"] == 1 and p["options"]["story-marker"] is False


def test_the_same_seed_gives_byte_identical_files_and_another_seed_does_not(tmp_path):
    a, b, c = run_export(tmp_path, name="a"), run_export(tmp_path, name="b"), run_export(tmp_path, name="c", seed="6")
    assert all((a / n).read_bytes() == (b / n).read_bytes() for n in ("traces.jsonl", "logs.jsonl", "shapes.yaml"))
    assert (c / "traces.jsonl").read_bytes() != (a / "traces.jsonl").read_bytes()


def test_lines_are_in_time_order_hold_a_trace_whole_and_stay_under_the_size_limit(tmp_path, monkeypatch):
    d = run_export(tmp_path)
    for name in ("traces.jsonl", "logs.jsonl"):
        ls = lines(d, name)
        # a line that carries on a trace cut over several lines keeps its place next to the first piece, so it may start later than the lines after it
        firsts = [min(int(x) for x in TIME.findall(l) if int(x) > 0) for i, l in enumerate(ls)
                  if not (name == "traces.jsonl" and i and {sp["traceId"] for sp in spans_of(l)} & {sp["traceId"] for sp in spans_of(ls[i - 1])})]
        assert firsts == sorted(firsts)                                                   # the replayer sends a line at its earliest event
    def placed(file):
        at = {}
        for n, l in enumerate(lines(file[0], file[1])):
            for tid in {sp["traceId"] for sp in spans_of(l)}:
                at.setdefault(tid, []).append((n, len(l)))
        return at
    at = placed((d, "traces.jsonl"))
    split = {t: p for t, p in at.items() if len(p) > 1}
    assert len(split) <= 2                                                                # the runaway valuation traces are the only ones too big for a line
    for p in split.values():
        assert [n for n, _ in p] == list(range(p[0][0], p[0][0] + len(p))) and sum(size for _, size in p) > export.MAX_LINE_BYTES   # neighbouring lines, and only because it did not fit one
    # a small limit cuts lines in halves: none is longer, no event is lost, and the traces are in neighbouring lines
    monkeypatch.setattr(export, "MAX_LINE_BYTES", 40_000)
    small = run_export(tmp_path, name="small")
    assert max(len(l) for n in ("traces.jsonl", "logs.jsonl") for l in lines(small, n)) <= 40_000
    assert recount(small)[0] == recount(d)[0] and len(lines(small, "traces.jsonl")) > len(lines(d, "traces.jsonl"))
    assert any(len(p) > 1 for p in placed((small, "traces.jsonl")).values())


def test_nothing_is_written_when_validation_fails_or_for_a_dry_run(tmp_path, monkeypatch):
    cli.main(["--start", START, "--showcase", "--hours", "1", "--showcase-rate", "30", "--seed", "5", "--export", str(tmp_path / "dry"), "--dry-run"])
    assert not (tmp_path / "dry").exists() and runs_log() == ""
    monkeypatch.setattr(cli, "validate", lambda *a: ["R2 broken on purpose"])
    with pytest.raises(SystemExit):
        cli.main(["--start", START, "--showcase", "--hours", "1", "--showcase-rate", "30", "--seed", "5", "--export", str(tmp_path / "bad")])
    assert not (tmp_path / "bad").exists() and runs_log() == ""


def test_an_export_sends_nothing_takes_no_environment_and_leaves_the_directory_alone_once_written(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "send", lambda key: pytest.fail("an export must not send"))
    with pytest.raises(SystemExit) as e:
        run_export(tmp_path, "--env-name", "simulated-ai-in-finance-demo", name="x")
    assert e.value.code == 2 and not (tmp_path / "x").exists()
    d = run_export(tmp_path)
    before = (d / "traces.jsonl").read_bytes()
    with pytest.raises(SystemExit) as e:
        run_export(tmp_path, seed="9")                                                   # the same directory again
    assert e.value.code == 2 and (d / "traces.jsonl").read_bytes() == before


def test_an_export_is_one_runs_log_line_without_an_environment_that_blocks_no_window(tmp_path):
    d = run_export(tmp_path)
    (line,) = runs_log().splitlines()
    assert line.split()[1] == "export" and "env=" not in line and "seed=5 " in line and "story_seed=3 " in line
    assert f"build_id={shape(d)['provenance']['build-id']} " in line and "window=2026-10-13T04:00:00Z..2026-10-13T05:2" in line   # 1 h of starts, then about 20 min for the last conversations to finish
    day = parse_utc("2026-10-13T04:00Z")
    assert runlog.find_overlap("simulated-ai-in-finance-demo", day, day + 3600 * 10**9) is None   # a send of the same hours stays possible


def test_the_story_marker_names_the_story_in_force_and_is_off_by_default(tmp_path):
    def stories(d):
        found = {}
        for l in lines(d, "traces.jsonl"):
            for sp in spans_of(l):
                a = {x["key"]: x["value"].get("stringValue") for x in sp["attributes"]}
                found[(sp["traceId"], sp["spanId"])] = (int(sp["startTimeUnixNano"]), a.get("app.story"))
        return found
    plain = run_export(tmp_path)
    marked_dir = run_export(tmp_path, "--story-marker", name="marked")
    assert {v for _, v in stories(plain).values()} == {None}
    marked = stories(marked_dir)
    assert {v for _, v in marked.values()} - {None} <= set(beats.STORIES) and len({v for _, v in marked.values()} - {None}) >= 3
    # a span carries the story whose beat is in force when it starts, and none outside every story
    for t, story in marked.values():
        assert story == beats.story_at(t)
    assert '"app.story"' in (marked_dir / "logs.jsonl").read_text() and '"app.story"' not in (plain / "logs.jsonl").read_text()


def test_a_showcase_of_a_day_keeps_the_daytime_shape_real_lengths_the_customers_that_follow_the_volume_and_is_a_day_long_pass(tmp_path):
    d = run_export(tmp_path, rate="8", hours="24")
    (line,) = runs_log().splitlines()
    assert "customers=300 " in line and "daytime=True " in line and "real_up_to_h=7 " in line and "window=2026-10-13T04:00:00Z..2026-10-14T04:2" in line
    # the replayer plays passes one capture span (first to last event) apart. Conversations start through the whole 24 h (the window is longer by the time they
    # need to finish), so the span is 24 h less the gaps at both ends: seconds at the real volume, some minutes at this sparse rate
    s = shape(d)
    span = parse_utc(s["end-time"]) - parse_utc(s["start-time"])
    assert 23 * 3600 * 10**9 < span < 24 * 3600 * 10**9 + 10 * 60 * 10**9 and s["start-time"].startswith("2026-10-13T04:")
    # conversations start by the Eastern clock: the six night hours are a small part of a day
    starts = [int(sp["startTimeUnixNano"]) for l in lines(d, "traces.jsonl") for sp in spans_of(l) if sp["name"] == "POST" and "parentSpanId" not in sp]
    eastern_hour = lambda ns: (ns // (3600 * 10**9) - 4) % 24
    night, day = sum(eastern_hour(t) < 6 for t in starts), sum(8 <= eastern_hour(t) < 20 for t in starts)
    assert len(starts) > 100 and night * 6 < day


def test_the_start_is_required_each_shape_has_its_own_directory_and_a_rewrite_manifest_gives_every_order_a_new_build_id(tmp_path):
    with pytest.raises(SystemExit) as e:
        cli.main(["--showcase", "--hours", "1", "--export", str(tmp_path / "x")])      # no fixed anchor: the start decides the Eastern hour the file begins at
    assert e.value.code == 2 and not (tmp_path / "x").exists()
    all_dir = run_export(tmp_path, name="shapes")
    one = run_export(tmp_path, "--story", "market-sell-off", name="shapes2")
    assert (all_dir.name, one.name) == ("concierge-all-stories-1h", "concierge-market-sell-off-1h") and shape(one)["name"] == one.name
    assert {p.name for p in all_dir.iterdir()} == {"traces.jsonl", "logs.jsonl", "shapes.yaml", "rewrite-manifest.yaml"}
    m = yaml.safe_load((all_dir / "rewrite-manifest.yaml").read_text())["rewrite-manifest"]
    assert (m["version"], m["scope"]) == (1, "per-request") and [r["attribute"] for r in m["rewrite"]] == ["build.id"] and m["rewrite"][0]["keep-segments"] == -1
