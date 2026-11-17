"""Run the Concierge generator (dry run, validation only) once per story seed and report the seeds that fail validation.

A manual check for rare, seed-dependent validation failures, such as the R2 flake of test_a_run_of_six_hours_has_runaway_conversations_on_most_seeds
(about 3 story seeds in 1,600 failed). The default run is the window of that test with --seed 3 and story seeds 0-2039: about 20 min on 4 cores.
Fully offline: no .env, no keys, no runs.log, nothing sent.

Usage: python3 -m tools.story_seed_sweep [--from 0] [--to 2040] [--seed 3] [--jobs 4] [--chunk 50]
Each chunk of seeds runs in a process of its own, which keeps memory flat. Exits 1 when any seed fails.
"""
import argparse, contextlib, io, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

RUN = ["--start", "2026-10-27T11:00Z", "--hours", "6", "--per-day", "250", "--max-age-days", "99999", "--dry-run"]


def worker(seed, lo, hi):
    """Runs story seeds lo..hi-1 in this process; prints one line per seed."""
    from common import env
    from concierge import cli
    env.ENV_FILE = env.ROOT / "no.env"   # offline: without a key a dry run asks Honeycomb nothing
    for k in ("HONEYCOMB_API_KEY", "TRADING_HONEYCOMB_API_KEY", "SIM_HONEYCOMB_API_KEY"):
        os.environ.pop(k, None)
    for ss in range(lo, hi):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                cli.main([*RUN, "--seed", str(seed), "--story-seed", str(ss)])
            print(f"story seed {ss}: ok", flush=True)
        except SystemExit as e:
            text = out.getvalue()
            why = [l.strip() for l in text.split("VALIDATION FAILED", 1)[1].splitlines()[1:]] if "VALIDATION FAILED" in text else [f"exit {e}"]
            print(f"story seed {ss}: FAILED {' | '.join(why)}", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m tools.story_seed_sweep")
    ap.add_argument("--from", dest="lo", type=int, default=0, help="first story seed (default 0)")
    ap.add_argument("--to", dest="hi", type=int, default=2040, help="story seed to stop before (default 2040)")
    ap.add_argument("--seed", type=int, default=3, help="the generator seed (default 3, as in the test)")
    ap.add_argument("--jobs", type=int, default=4, help="processes at a time (default 4)")
    ap.add_argument("--chunk", type=int, default=50, help="story seeds per process (default 50)")
    ap.add_argument("--worker", nargs=2, type=int, metavar=("LO", "HI"), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.worker:
        return worker(a.seed, *a.worker)

    def chunk(lo):
        cmd = [sys.executable, "-m", "tools.story_seed_sweep", "--seed", str(a.seed), "--worker", str(lo), str(min(lo + a.chunk, a.hi))]
        r = subprocess.run(cmd, capture_output=True, text=True)
        lines = r.stdout.splitlines()
        if r.returncode:
            lines.append(f"story seeds {lo}-{min(lo + a.chunk, a.hi) - 1}: worker exited {r.returncode}: {r.stderr.strip().splitlines()[-1:]}")
        bad = [l for l in lines if "ok" != l.rsplit(" ", 1)[-1]]
        print(f"story seeds {lo}-{min(lo + a.chunk, a.hi) - 1}: {len(lines) - len(bad)} ok" + "".join(f"\n  {l}" for l in bad), flush=True)
        return bad

    with ThreadPoolExecutor(a.jobs) as pool:
        bad = [l for b in pool.map(chunk, range(a.lo, a.hi, a.chunk)) for l in b]
    print(f"\n{a.hi - a.lo - len(bad)} of {a.hi - a.lo} story seeds passed (seed {a.seed})")
    if bad:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
