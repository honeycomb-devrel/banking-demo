"""The Financial Agents suite (issues #37, #38, #39): the nine shapes exported with fixed seeds."""
import json
from collections import Counter
from pathlib import Path

import pytest
import yaml

from common import env, runlog
from concierge import beats, publish, suite


def spans(d):
    for line in (d / "traces.jsonl").read_text().splitlines():
        for res in json.loads(line)["resourceSpans"]:
            for scope in res["scopeSpans"]:
                for sp in scope["spans"]:
                    yield sp, {a["key"]: next(iter(a["value"].values())) for a in sp.get("attributes", [])}


def test_the_all_stories_shape_is_the_one_exclusive_shape_and_the_eight_single_story_shapes_are_not():
    assert [s.dir for s in suite.SHAPES if s.exclusive] == ["all-stories"]
    singles = [s for s in suite.SHAPES if not s.exclusive]
    assert [s.stories for s in singles] == [(n,) for n in suite.STORIES] and len(singles) == 8
    assert len({s.seed for s in suite.SHAPES}) == 9                      # no two shapes share their people and conversations
    assert suite.SHAPES[0].hours == 1 and {s.hours for s in singles} == {24}


def test_the_one_hour_export_holds_every_story_and_every_outcome_the_stories_produce(tmp_path):
    (d,) = map(Path, suite.export(tmp_path, ["all-stories"]))
    marked = Counter(a["app.story"] for _, a in spans(d) if "app.story" in a)
    assert set(marked) == set(suite.STORIES) and min(marked.values()) > 50      # every story is in the data, named by app.story
    scenarios = Counter(a["app.scenario"] for sp, a in spans(d) if sp["name"] == "invoke_agent Concierge")
    assert {"timeout", "client_abandoned", "agent_bug", "context_overflow"} <= set(scenarios)
    assert any(a.get("http.response.status_code") == "429" for _, a in spans(d))      # provider 429 and its retry
    assert scenarios["normal"] > scenarios["timeout"] > 0                            # the odd ones stay a small share


def signature(d):
    """What a shape's data shows of its story, measured on the spans and logs that carry app.story (the day around the story is ordinary traffic and would dilute it)."""
    turns = abandoned = bug = r429 = chats = portfolio_timeouts = unsupported = judged = 0
    stories = set()
    for sp, a in spans(d):
        if "app.story" not in a:
            continue
        stories.add(a["app.story"])
        if sp["name"] == "invoke_agent Concierge":
            turns += 1
            abandoned += a["app.scenario"] == "client_abandoned"
            bug += a["app.scenario"] == "agent_bug"
        chats += sp["name"].startswith("chat ")
        r429 += a.get("http.response.status_code") == "429"
        portfolio_timeouts += sp["name"] == "execute_tool get_portfolio_breakdown" and sp.get("status", {}).get("code") == 2
    for line in (d / "logs.jsonl").read_text().splitlines():
        for res in json.loads(line)["resourceLogs"]:
            for scope in res["scopeLogs"]:
                for rec in scope["logRecords"]:
                    a = {x["key"]: next(iter(x["value"].values())) for x in rec["attributes"]}
                    if a.get("gen_ai.evaluation.name") == "hallucination" and "app.story" in a:
                        judged += 1
                        unsupported += a["gen_ai.evaluation.score.label"] == "fail"
    return {"stories": stories, "429": r429 / chats, "agent_bug": bug, "abandoned": abandoned / turns, "portfolio_timeouts": portfolio_timeouts, "unsupported": unsupported / judged}


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    """All nine shapes exported with the suite's seeds, at 300 conversations a day instead of 1,000 (so the test takes a minute and a half, not six)."""
    out = tmp_path_factory.mktemp("suite")
    with pytest.MonkeyPatch.context() as mp:   # the autouse isolation of conftest.py is per test: a module fixture needs its own (no real .env, no real runs.log)
        mp.setattr(env, "ENV_FILE", out / "no.env")
        mp.setattr(runlog, "RUNS_LOG", out / "runs.log")
        return out, suite.export(out, per_day=300)


def test_each_single_story_shape_carries_its_own_stories_signature_and_not_the_others(exported):
    sig = {name: signature(Path(d)) for name, d in zip(suite.STORIES, exported[1][1:])}
    assert all(s["stories"] == {name} for name, s in sig.items())                    # app.story names the one story of the file, and no other
    own = {"rate-limit-afternoon": "429", "app-hangs-on-send": "abandoned", "prompt-change-lowers-quality": "unsupported",
           "portfolio-service-timeouts": "portfolio_timeouts", "portfolio-specialist-totals-bug": "agent_bug"}
    for name, measure in own.items():
        others = [s[measure] for n, s in sig.items() if n != name]
        assert sig[name][measure] > 2 * max(others) > 0 or (measure == "agent_bug" and sig[name][measure] > 0 == max(others)), (name, measure, sig)


def test_a_story_that_fits_the_day_plays_once_in_its_own_hours_and_ends_inside_the_file_a_longer_one_is_its_first_24_h(tmp_path):
    from common.timeutil import parse_utc
    start = parse_utc(suite.ANCHOR)
    for name in suite.STORIES:
        at = suite.story_time(name)
        if beats.length(name) > suite.REAL_UP_TO_H:
            assert at == start                                                           # the slice from the start of the story
        else:
            lo, hi = beats.STORIES[name].hours
            assert start < at and at + int(beats.length(name) * beats.HOUR) < start + 24 * beats.HOUR - 20 * 60 * 10**9   # a whole story, with the file still going after it
            assert lo <= (at - (start - 4 * beats.HOUR)) / beats.HOUR <= hi             # UTC hour of day, inside the story's hours
        assert f"{name}@" in " ".join(suite.argv(next(s for s in suite.SHAPES if s.stories == (name,)), "x"))


def count(path, top, inner, rows):
    """The events in a JSONL file of request bodies."""
    return sum(len(sc[rows]) for line in path.read_text().splitlines() for res in json.loads(line)[top] for sc in res[inner])


def test_the_published_tree_has_the_nine_directories_the_computed_fields_of_the_data_and_one_exclusive_shape_in_the_fragment(exported, tmp_path):
    out, dirs = exported
    tree = tmp_path / "tree"
    rows = publish.publish(out, tree)
    prefix = tree / "shapes" / "fintech" / "financial-agents"
    assert sorted(p.name for p in prefix.iterdir()) == sorted(s.dir for s in suite.SHAPES)
    for s, export_dir in zip(suite.SHAPES, dirs):
        shape = yaml.safe_load((prefix / s.dir / "shapes.yaml").read_text())["replay-shape"]
        assert shape["files"] == [{"name": "jsonl/traces.jsonl", "signal": "traces"}, {"name": "jsonl/logs.jsonl", "signal": "logs"}]
        counts = [count(prefix / s.dir / "jsonl" / f, top, inner, rows_)
                  for f, top, inner, rows_ in (("traces.jsonl", "resourceSpans", "scopeSpans", "spans"), ("logs.jsonl", "resourceLogs", "scopeLogs", "logRecords"))]
        assert [shape["event-breakdown"]["trace-spans"], shape["event-breakdown"]["log-records"]] == counts and shape["total-events"] == sum(counts) == rows[s.dir][0]
        assert shape.get("exclusive") == (True if s.exclusive else None)                     # exclusive on the all-stories shape only
        assert (prefix / s.dir / "rewrite-manifest.yaml").read_text() == (Path(export_dir) / "rewrite-manifest.yaml").read_text()
        assert "TODO" not in (prefix / s.dir / "shapes.yaml").read_text()
        assert s.exclusive or ("app.story" in shape["description"] and s.stories[0] in shape["description"])       # a newcomer is told how to find the story
    group = yaml.safe_load((tree / "menu-items.fragment.yaml").read_text())
    (g,) = group
    assert g["id"] == "financial-agents-suite" and g["shapes"] == [f"fintech/financial-agents/{s.dir}" for s in suite.SHAPES]   # all nine, the exclusive one first
    names = [yaml.safe_load((prefix / s.dir / "shapes.yaml").read_text())["replay-shape"]["name"] for s in suite.SHAPES]
    assert len(set(names)) == 9
    with pytest.raises(SystemExit):
        publish.publish(out, tree)                                                          # an existing tree is not overwritten


def test_the_exclusive_rule_refuses_an_exclusive_single_story_shape(tmp_path):
    for s in suite.SHAPES:
        d = tmp_path / "p" / s.dir
        d.mkdir(parents=True)
        (d / "shapes.yaml").write_text(yaml.safe_dump({"replay-shape": {"exclusive": True} if s.exclusive else {}}))
    publish.check_exclusive(tmp_path, "p")
    (tmp_path / "p" / "market-sell-off" / "shapes.yaml").write_text(yaml.safe_dump({"replay-shape": {"exclusive": True}}))
    with pytest.raises(SystemExit):
        publish.check_exclusive(tmp_path, "p")


def test_the_prose_file_is_complete_and_the_command_refuses_a_todo_or_a_missing_shape(tmp_path):
    prose = publish.load_prose()
    assert set(prose["shapes"]) == {s.dir for s in suite.SHAPES}
    text = Path(publish.PROSE_FILE).read_text()
    for name, broken in (("todo.yaml", text.replace("Every Financial Agents story once", "TODO", 1)), ("short.yaml", text.split("  rate-limit-afternoon:")[0])):
        (tmp_path / name).write_text(broken)
        with pytest.raises(SystemExit):
            publish.load_prose(tmp_path / name)
