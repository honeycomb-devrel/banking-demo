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


def find_overlap(env, start, end):
    """The window string of a run for `env` in runs.log that overlaps [start, end) (epoch ns), or None."""
    if not RUNS_LOG.exists():
        return None
    for line in RUNS_LOG.read_text().splitlines():
        if f"env={env} " in line and "window=" in line:
            w = line.split("window=")[1].split()[0]
            s, e = (parse_utc(x) for x in w.split(".."))
            if start < e and s < end:
                return w
    return None
