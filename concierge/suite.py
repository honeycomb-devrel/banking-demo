"""The Financial Agents suite (issues #37, #38, #39): the nine shapes of the takeout menu group, exported with fixed seeds.

One shape plays all eight stories in one hour (the exclusive item of the group); eight shapes play one story each in 24 h (the individual picks).
`export` writes one directory per shape, with the files of `--export` (traces.jsonl, logs.jsonl, shapes.yaml, rewrite-manifest.yaml).
Run from the repo root:  python3 -m concierge.suite export DIR [--only NAME ...] [--dry-run]
"""
import argparse, os, random, types
from dataclasses import dataclass

from common.timeutil import MIN, fmt_utc, parse_utc
from . import beats, cli

ANCHOR = "2026-10-13T04:00Z"   # a Tuesday, midnight US Eastern in daylight time: the night at the end of a file joins the night at its start
SEED = 1                       # the run seed of the first shape; the next shape takes SEED + 1, and so on
STORY_SEED = 37
PER_DAY = 1000                 # conversations on an average weekday in a 24 h shape: the most that needs no #41 (customer limit). 250 is what the environment holds per day
CUSTOMERS = 480                # at 1,000 a day, about 2 conversations each
REAL_UP_TO_H = 7               # as in a showcase of a day: a story of this many hours or less plays once at real length; a longer one is a 24 h slice from its start
STORIES = ("rate-limit-afternoon", "trades-service-slow", "market-sell-off", "busy-rebalance-morning",
           "portfolio-service-timeouts", "app-hangs-on-send", "prompt-change-lowers-quality", "portfolio-specialist-totals-bug")


@dataclass(frozen=True)
class Shape:
    dir: str            # the directory name under the export directory (and the last part of the menu path)
    stories: tuple
    hours: int
    exclusive: bool     # the all-stories shape is the group's one exclusive item; it cannot be ordered with the single-story picks
    seed: int


SHAPES = [Shape("all-stories", STORIES, 1, True, SEED), *(Shape(n, (n,), 24, False, SEED + 1 + i) for i, n in enumerate(STORIES))]


def export_dir(out_dir, shape):
    """Where `--export out_dir` puts `shape`: out_dir/<shape name of the exporter> (all-stories: concierge-8-stories-1h; a story: concierge-<story>-24h)."""
    return os.path.join(out_dir, cli.export_name(types.SimpleNamespace(hours=shape.hours), shape.stories))


def story_time(name):
    """When the single story `name` begins in its 24 h shape (ANCHOR plus a fixed offset). A story that fits the day (REAL_UP_TO_H hours or less) plays once at real
    length at a time of its own hours (the sell-off at the open, the release bug on a weekday afternoon), drawn from STORY_SEED; a longer one cannot fit, so the shape is its
    first 24 h at the real intensity and it begins with the file."""
    anchor = parse_utc(ANCHOR)
    if beats.length(name) > REAL_UP_TO_H:
        return anchor
    lo, hi = beats.STORIES[name].hours
    midnight = anchor - 4 * beats.HOUR   # the anchor is 04:00Z, and the hours of a story are UTC hours of day
    return midnight + int(random.Random(f"{STORY_SEED}:{name}").uniform(lo, hi) * 60) * MIN


def argv(shape, out, per_day=PER_DAY):
    """The command line of `python3 -m concierge` that exports `shape` into `out`/<shape name> (see export_dir)."""
    common = ["--start", ANCHOR, "--hours", str(shape.hours), "--seed", str(shape.seed), "--story-seed", str(STORY_SEED), "--story-marker", "--export", os.fspath(out)]
    if shape.hours == 1:   # every story once, one after another, in dense even traffic
        return ["--showcase", *common, *[x for n in shape.stories for x in ("--story", n)]]
    (name,) = shape.stories   # ordinary traffic for a day, with the story played once
    return [*common, "--per-day", str(per_day), "--customers", str(CUSTOMERS), "--story", f"{name}@{fmt_utc(story_time(name))}"]


def export(out_dir, names=None, dry_run=False, per_day=PER_DAY):
    """Export the shapes called `names` (default: all nine) into out_dir, one directory each (export_dir). Returns those directories."""
    wanted = [s for s in SHAPES if not names or s.dir in names]
    if unknown := set(names or ()) - {s.dir for s in SHAPES}:
        raise SystemExit(f"Unknown shape {sorted(unknown)}. Known shapes: {', '.join(s.dir for s in SHAPES)}")
    for s in wanted:
        print(f"\n=== {s.dir} ({s.hours} h{', exclusive' if s.exclusive else ''})")
        cli.main([*argv(s, out_dir, per_day), *(["--dry-run"] if dry_run else [])])
    return [export_dir(out_dir, s) for s in wanted]


def main(argv_=None):
    ap = argparse.ArgumentParser(prog="python3 -m concierge.suite", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    ex = sub.add_parser("export", help="write the shapes' JSONL files and shapes.yaml into DIR/<shape name>/")
    ex.add_argument("dir")
    ex.add_argument("--only", action="append", metavar="SHAPE", help="only this shape (repeat for several); default: all nine")
    ex.add_argument("--per-day", type=float, default=PER_DAY, help="conversations on an average weekday in the 24 h shapes (default %(default)g)")
    ex.add_argument("--dry-run", action="store_true", help="build and check everything, write nothing")
    a = ap.parse_args(argv_)
    export(a.dir, a.only, a.dry_run, a.per_day)


if __name__ == "__main__":
    main()
