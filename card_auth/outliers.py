"""Backfill short latency spikes on top of an existing baseline.

Each spike sends extra traffic for the affected population only: Summit
Community Bank fleet cards at QuickFuel Truck Plaza stores. All of these
stores use one acquirer (Frontier Fleet Acquiring), and the cards belong to
several fleet customers.

Usage:
  python3 -m card_auth.outliers --run-id <baseline run.id> \
      --moderate 2026-10-14T02:10Z --major 2026-10-14T05:40Z [--moderate ...] [--dry-run]

Use the baseline's run.id, so run.id does not show up in BubbleUp.
"""
import argparse, math, random, time

from common import env, runlog
from common.timeutil import MIN, fmt_utc, parse_utc
from . import model as m

KINDS = {"moderate": (10, 4500), "major": (6, 34000)}  # minutes, peak issuer wait ms


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True, help="run.id printed by card_auth.baseline")
    ap.add_argument("--moderate", action="append", default=[], help="UTC spike start (~4-5 s waits)")
    ap.add_argument("--major", action="append", default=[], help="UTC spike start (~30 s waits)")
    ap.add_argument("--rate", type=float, default=0.25, help="affected traces per second during a spike")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, send nothing")
    a = ap.parse_args(argv)

    spikes = sorted([(parse_utc(s), k) for k in KINDS for s in getattr(a, k)])
    if not spikes:
        raise SystemExit("Give at least one --moderate or --major time.")
    for s, k in spikes:
        e = s + KINDS[k][0] * MIN
        if e > time.time_ns():
            raise SystemExit(f"{k} spike at {fmt_utc(s)} ends in the future.")
        print(f"{k:8} {fmt_utc(s)} -> {fmt_utc(e)} peak {KINDS[k][1]} ms")
    if a.dry_run:
        return

    env.load_env()
    m.init(a.run_id)
    m.rng.seed(random.SystemRandom().getrandbits(64))

    n, late_n, to_n = 0, 0, 0
    for s, k in spikes:
        dur, peak = KINDS[k]
        e = s + dur * MIN
        t = s
        while t < e:
            f = math.sin(math.pi * (t - s) / (e - s))  # ramp up, then down
            late, to, _ = m.emit(t, spike=(peak, f), cust=m.rng.choice(m.AFFECTED_CARDS),
                                 st=m.rng.choice(m.FLEET_STORES))
            n += 1; late_n += late; to_n += to
            t += int(m.rng.expovariate(a.rate) * 1e9)

    m.shutdown()
    summary = (f"run_id={a.run_id} outlier_traces={n} late={late_n} acquirer_timeouts={to_n} "
               f"spikes={','.join(f'{k}@{fmt_utc(s)}' for s, k in spikes)}")
    print(summary)
    runlog.log_run("outliers", summary)


if __name__ == "__main__":
    main()
