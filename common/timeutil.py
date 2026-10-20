"""UTC time helpers. All timestamps in this repo are epoch nanoseconds."""
import datetime as dt

MIN = 60 * 10**9


def parse_utc(s):
    """'2026-10-15T03:00Z' or '2026-10-15T03:00:00+00:00' -> epoch ns. A time without a zone is UTC."""
    d = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp() * 1e9)


def fmt_utc(ns):
    return dt.datetime.fromtimestamp(ns / 1e9, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
