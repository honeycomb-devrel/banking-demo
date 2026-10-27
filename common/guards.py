"""Checks that every script makes before it sends anything to Honeycomb."""
import os
import time

from . import runlog
from .timeutil import MIN, fmt_utc

DAY = 24 * 60 * MIN
MAX_AGE_DAYS = 30  # Honeycomb keeps about 60 days; events up to 30 days old were tested, older ones never


def check_window(start, end, max_age_days=MAX_AGE_DAYS):
    """Exit unless the window [start, end) (epoch ns) ended at least 1 h ago and started at most `max_age_days` ago."""
    now = time.time_ns()
    if end > now - 60 * MIN:
        raise SystemExit(f"End {fmt_utc(end)} is less than 1 h before now. Pick an earlier start.")
    if start < now - max_age_days * DAY:
        raise SystemExit(f"Start {fmt_utc(start)} is more than {max_age_days} days ago. Honeycomb keeps about 60 days and events older than "
                         f"{MAX_AGE_DAYS} days were never tested. Pass --max-age-days N to allow an older window.")


def name_var(key_var):
    """The variable that names the environment a key belongs to: SIM_HONEYCOMB_API_KEY -> SIM_HONEYCOMB_ENV_NAME."""
    return key_var.replace("_API_KEY", "_ENV_NAME")


def target(key_var, given=None, send=True):
    """(key, environment name) for a script that uses the ingest key in `key_var`.

    The name comes from .env next to the key (see name_var), lower case, so that a typo or another capitalisation cannot defeat the guards
    that compare environment names. `given` (--env-name) may only repeat it. Sending needs both the key and the name; a dry run needs neither
    and falls back to `given` for the overlap check."""
    var = name_var(key_var)
    name = os.environ.get(var, "").strip().lower()
    given = (given or "").strip().lower()
    if given and name and given != name:
        raise SystemExit(f"--env-name {given} is not {var}={name} in .env. The key decides where the data goes; fix one of them.")
    key = os.environ.get(key_var)
    if send and not (key and name):
        raise SystemExit(f"Sending needs {key_var} and {var} (the environment that key belongs to) in .env (or use --dry-run).")
    return key, name or given or None


def check_overlap(env_name, windows, dry_run, kinds=None):
    """Exit when a window [start, end) of `windows` overlaps a run already in runs.log for `env_name`. A dry run prints a warning instead,
    because the real send will refuse; without a name it says that nothing was checked. `kinds` limits the runs.log lines that count."""
    if not env_name:
        if dry_run:
            print("No overlap check: no environment name. Set the *_ENV_NAME variable next to the key in .env, or pass --env-name.")
        return
    for start, end in windows:
        found = runlog.find_overlap(env_name, start, end, kinds)
        if found and dry_run:
            print(f"WARNING: the window overlaps a run already in runs.log for env {env_name}: {found}. The real send will refuse it.")
        elif found:
            raise SystemExit(f"Window overlaps a run already in runs.log for env {env_name}: {found}")
