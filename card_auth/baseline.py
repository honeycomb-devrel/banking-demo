"""Backfill normal card-authorization traffic (no spikes) into Honeycomb.

Usage:
  python3 -m card_auth.baseline --start 2026-10-14T00:00Z --hours 8 [--rate 0.5] [--dry-run]

Prints the run.id at the end. Pass that run.id to card_auth.outliers so the
outliers carry the same run.id as their baseline.
"""
import argparse, math, random, time

from common import env, runlog
from common.timeutil import MIN, fmt_utc, parse_utc
from . import model as m


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="UTC start, e.g. 2026-10-14T00:00Z")
    ap.add_argument("--hours", type=float, default=8)
    ap.add_argument("--rate", type=float, default=0.5, help="average traces per second")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, send nothing")
    a = ap.parse_args(argv)

    start = parse_utc(a.start)
    end = start + int(a.hours * 60 * MIN)
    if end > time.time_ns():
        raise SystemExit(f"End {fmt_utc(end)} is in the future. Pick an earlier start.")
    print(f"baseline window {fmt_utc(start)} -> {fmt_utc(end)} ({a.hours} h, ~{int(a.rate * a.hours * 3600)} traces)")
    if a.dry_run:
        return

    env.load_env()
    run_id = runlog.new_run_id()
    m.init(run_id)
    m.rng.seed(random.SystemRandom().getrandbits(64))

    t, n, late_n = start, 0, 0
    while t < end:
        late, _, _ = m.emit(t)
        n += 1; late_n += late
        hour = (t / 1e9 / 3600) % 24  # UTC hour; US traffic peaks around 18Z
        rate = a.rate * (1 + 0.4 * math.sin(2 * math.pi * (hour - 12) / 24))
        t += int(m.rng.expovariate(rate) * 1e9)

    m.shutdown()
    summary = f"run_id={run_id} traces={n} late={late_n} window={fmt_utc(start)}..{fmt_utc(end)}"
    print(summary)
    runlog.log_run("baseline", summary)


if __name__ == "__main__":
    main()
