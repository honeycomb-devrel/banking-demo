"""The Financial Agents suite (issues #37, #38): the nine shapes exported with fixed seeds."""
import json
from pathlib import Path
from collections import Counter

from concierge import suite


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
