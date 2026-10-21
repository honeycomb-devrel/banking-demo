"""runs.log: one line per backfill, used to find free time windows and to refuse overlapping sends."""
import time
import uuid

from .env import ROOT
from .timeutil import fmt_utc, parse_utc

RUNS_LOG = ROOT / "runs.log"


def new_run_id():
    return f"run-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{uuid.uuid4().hex[:6]}"


def log_run(kind, summary):
    """Append one line to runs.log."""
    with open(RUNS_LOG, "a") as f:
        f.write(f"{fmt_utc(time.time_ns())} {kind} {summary}\n")


def reset_env(env):
    """Record that the Honeycomb environment `env` was deleted and created again: runs before this line no longer count as data in it."""
    log_run("env-reset", f"env={env} (the environment was deleted and created again; earlier runs for it are gone)")


def find_overlap(env, start, end):
    """The window string of a run for `env` in runs.log that overlaps [start, end) (epoch ns), or None.
    Runs before the latest `env-reset` line for `env` are ignored."""
    if not RUNS_LOG.exists():
        return None
    lines = RUNS_LOG.read_text().splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if " env-reset " in lines[i] and f"env={env} " in lines[i]:
            lines = lines[i + 1:]
            break
    for line in lines:
        if f"env={env} " in line and "window=" in line:
            w = line.split("window=")[1].split()[0]
            s, e = (parse_utc(x) for x in w.split(".."))
            if start < e and s < end:
                return w
    return None
