"""runs.log: one line per backfill, used to find free time windows and to refuse overlapping sends."""
import time
import uuid

from .env import ROOT
from .timeutil import fmt_utc, parse_utc

RUNS_LOG = ROOT / "runs.log"


def new_build_id():
    return f"build-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{uuid.uuid4().hex[:6]}"


def log_run(kind, summary):
    """Append one line to runs.log."""
    with open(RUNS_LOG, "a") as f:
        f.write(f"{fmt_utc(time.time_ns())} {kind} {summary}\n")


def start_run(kind, summary):
    """Append the line of a run that is about to send, marked `status=pending`. find_overlap counts it, so the window is blocked from now on
    even if the send never finishes. Settle it with settle_run."""
    log_run(kind, f"{summary} status=pending")


def settle_run(kind, summary, status=None):
    """Replace the pending line of start_run(kind, summary): by the plain line when the send worked, or by one that ends in `status=...`
    ("failed", "partial") when it did not. The window stays blocked either way."""
    done = f"{summary} {status}" if status else summary
    old = f" {kind} {summary} status=pending"
    lines = RUNS_LOG.read_text().splitlines() if RUNS_LOG.exists() else []
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].endswith(old):
            del lines[i]
            RUNS_LOG.write_text("".join(f"{x}\n" for x in lines))
            break
    log_run(kind, done)


def reset_env(env):
    """Record that the Honeycomb environment `env` was deleted and created again: runs before this line no longer count as data in it."""
    log_run("env-reset", f"env={env.lower()} (the environment was deleted and created again; earlier runs for it are gone)")


def has_run(kind, *fields):
    """True when runs.log has a line of this kind (pending, failed or sent) that holds every one of the `fields` as a word."""
    if not RUNS_LOG.exists():
        return False
    return any(l.split()[1:2] == [kind] and all(f in l.split() for f in fields) for l in RUNS_LOG.read_text().splitlines())


def find_overlap(env, start, end, kinds=None):
    """The window string of a run for `env` (any capitalisation) in runs.log that overlaps [start, end) (epoch ns), or None.
    A pending, failed or partial run counts like a finished one. `kinds` limits the lines to those kinds (default: all).
    Runs before the latest `env-reset` line for `env` are ignored. A `window=` may hold several windows, joined by commas."""
    if not RUNS_LOG.exists():
        return None
    env = env.lower()
    lines = RUNS_LOG.read_text().splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if " env-reset " in lines[i] and f"env={env} " in lines[i].lower():
            lines = lines[i + 1:]
            break
    for line in lines:
        if f"env={env} " in line.lower() and "window=" in line and (kinds is None or line.split()[1] in kinds):
            for w in line.split("window=")[1].split()[0].split(","):
                s, e = (parse_utc(x) for x in w.split(".."))
                if start < e and s < end:
                    return w
    return None
