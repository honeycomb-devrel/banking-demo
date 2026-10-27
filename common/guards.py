"""Checks that every script makes before it sends anything to Honeycomb."""
import json
import os
import time
import urllib.request

from . import env, runlog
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


def env_name_of(key):
    """The Honeycomb environment name that an API key belongs to, in lower case, from Honeycomb's auth endpoint (read only). Exits when
    Honeycomb does not answer or does not accept the key. The key decides where data goes, so this is the only trustworthy name."""
    req = urllib.request.Request(f"{env.api_base()}/1/auth", headers={"X-Honeycomb-Team": key})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)["environment"]["slug"].lower()
    except Exception as e:
        raise SystemExit(f"Could not ask Honeycomb which environment the key belongs to ({type(e).__name__}). Check the key and the endpoint.")


def target(key_var, given=None, send=True):
    """(key, environment name) for a script that uses the ingest key in `key_var`.

    The name is what Honeycomb says the key belongs to (env_name_of), so the guards that compare environment names (overlap with runs.log,
    never trading-system-app) cannot be defeated by a typo. `given` (--env-name) may only repeat it. Sending needs the key. A dry run needs
    no key: without one it falls back to `given`, for the overlap check."""
    key, given = os.environ.get(key_var), (given or "").strip().lower()
    if not key:
        if send:
            raise SystemExit(f"Sending needs {key_var} in .env (or use --dry-run).")
        return None, given or None
    name = env_name_of(key)
    if given and given != name:
        raise SystemExit(f"--env-name {given} is not the environment of {key_var} ({name}). The key decides where the data goes.")
    return key, name


def check_overlap(env_name, windows, dry_run, kinds=None):
    """Exit when a window [start, end) of `windows` overlaps a run already in runs.log for `env_name`. A dry run prints a warning instead,
    because the real send will refuse; without a name it says that nothing was checked. `kinds` limits the runs.log lines that count."""
    if not env_name:
        if dry_run:
            print("No overlap check: no environment name. Add the key to .env, or pass --env-name.")
        return
    for start, end in windows:
        found = runlog.find_overlap(env_name, start, end, kinds)
        if found and dry_run:
            print(f"WARNING: the window overlaps a run already in runs.log for env {env_name}: {found}. The real send will refuse it.")
        elif found:
            raise SystemExit(f"Window overlaps a run already in runs.log for env {env_name}: {found}")
