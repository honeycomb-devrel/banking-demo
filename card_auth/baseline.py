"""Backfill normal card-authorization traffic (no spikes) into Honeycomb.

Usage:
  python3 -m card_auth.baseline --start 2026-10-14T00:00Z --hours 8 [--rate 0.5] [--dry-run]

Prints the build.id at the end. Pass that build.id to card_auth.outliers so the
outliers carry the same build.id as their baseline.

A real run needs HONEYCOMB_API_KEY in .env; the environment name comes from Honeycomb's answer for that key. It builds every trace in memory,
checks them, sends the root spans, and only then writes the final line of runs.log; a `status=pending` line stands in until the send is over.
"""
import argparse, math, random

from common import env, guards, runlog
from common.send import run_send
from common.timeutil import MIN, fmt_utc, parse_utc
from . import model as m


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="UTC start, e.g. 2026-10-14T00:00Z")
    ap.add_argument("--hours", type=float, default=8)
    ap.add_argument("--rate", type=float, default=0.5, help="average traces per second")
    ap.add_argument("--max-age-days", type=int, default=guards.MAX_AGE_DAYS, help="refuse a window that starts longer ago than this (default %(default)s)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, send nothing")
    a = ap.parse_args(argv)

    env.load_env()
    start = parse_utc(a.start)
    end = start + int(a.hours * 60 * MIN)
    guards.check_window(start, end, a.max_age_days)
    key, env_name = guards.target("HONEYCOMB_API_KEY", send=not a.dry_run)
    guards.check_overlap(env_name, [(start, end)], a.dry_run, kinds=("baseline",))  # outliers sit on a baseline on purpose
    print(f"baseline window {fmt_utc(start)} -> {fmt_utc(end)} ({a.hours} h, ~{int(a.rate * a.hours * 3600)} traces)")
    if a.dry_run:
        return

    build_id = runlog.new_build_id()
    m.init(build_id)
    m.rng.seed(random.SystemRandom().getrandbits(64))

    t, n, late_n = start, 0, 0
    while t < end:
        late, _, _ = m.emit(t)
        n += 1; late_n += late
        hour = (t / 1e9 / 3600) % 24  # UTC hour; US traffic peaks around 18Z
        rate = a.rate * (1 + 0.4 * math.sin(2 * math.pi * (hour - 12) / 24))
        t += int(m.rng.expovariate(rate) * 1e9)

    roots = m.finish([(start, end)])
    summary = f"build_id={build_id} env={env_name} traces={n} late={late_n} window={fmt_utc(start)}..{fmt_utc(end)}"
    run_send("baseline", summary, lambda: m.send(roots, key))


if __name__ == "__main__":
    main()
