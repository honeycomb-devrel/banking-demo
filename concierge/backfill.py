"""Backfill several days, one run per day, oldest first. A day already in runs.log for the environment is skipped.

    python3 -m concierge.backfill --start 2026-09-22T04:00Z --days 14 --env-name <env> --dry-run

A day is 24 h from --start; 04:00Z is midnight US Eastern during daylight time. Every day uses the same customer pool and its own
random seed (printed, and recorded in runs.log). Every story plays by default, at random times drawn once for the whole backfill (one story seed for all
days, so a story that runs across midnight is in both days); `--story NAME[@TIME]` limits it, `--no-stories` turns them off (see `python3 -m concierge --list-stories`).
"""
import argparse, secrets

from common import env, guards, runlog
from common.timeutil import MIN, fmt_utc, parse_utc
from . import cli


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m concierge.backfill")
    ap.add_argument("--start", required=True, help="UTC start of day 1, e.g. 2026-09-22T04:00Z")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--per-day", type=float, default=250, help="conversations on an average weekday")
    ap.add_argument("--seed", type=int, help="day i uses seed + i (default: every day draws its own fresh random seed, recorded in runs.log)")
    ap.add_argument("--customer-seed", type=int, default=1)
    ap.add_argument("--env-name", help="optional: must be the environment of SIM_HONEYCOMB_API_KEY (see concierge --help)")
    ap.add_argument("--max-age-days", type=int, default=guards.MAX_AGE_DAYS, help="refuse a day that starts longer ago than this (default %(default)s)")
    ap.add_argument("--story", action="append", metavar="NAME[@TIME]", help="play only these stories (default: all; see concierge --list-stories)")
    ap.add_argument("--no-stories", action="store_true")
    ap.add_argument("--story-seed", type=int, help="seed of the random story times for all days (default: a fresh random one, printed and recorded)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    env.load_env()
    _, env_name = guards.target("SIM_HONEYCOMB_API_KEY", a.env_name, send=not a.dry_run)
    story_seed = a.story_seed if a.story_seed is not None else secrets.randbelow(10**9)
    print(f"story seed {story_seed}")
    start, total, sent = parse_utc(a.start), [0, 0, 0, 0], []
    for i in range(a.days):
        s, e = start + i * 24 * 60 * MIN, start + (i + 1) * 24 * 60 * MIN
        if not a.dry_run and runlog.find_overlap(env_name, s, e):
            print(f"day {i + 1} {fmt_utc(s)}: already in runs.log, skipped (a status=pending, failed or partial line there needs a look)")
            continue
        args = ["--start", fmt_utc(s), "--hours", "24", "--per-day", str(a.per_day), "--customer-seed", str(a.customer_seed),
                "--max-age-days", str(a.max_age_days)]
        args += [] if a.seed is None else ["--seed", str(a.seed + i)]
        args += ["--dry-run"] if a.dry_run else []
        args += ["--env-name", env_name] if env_name else []
        args += ["--story-seed", str(story_seed)] + (["--no-stories"] if a.no_stories else [x for n in (a.story or []) for x in ("--story", n)])
        n = cli.main(args)
        total = [x + y for x, y in zip(total, n)]
        sent.append((fmt_utc(s)[:10], *n))
    print("\nper day (date, conversations, spans, log records, runaway conversations):")
    for row in sent:
        print("  ", *row)
    print(f"total: {total[0]} conversations ({total[3]} runaway), {total[1]} spans, {total[2]} log records, {total[1] + total[2]} events")


if __name__ == "__main__":
    main()
