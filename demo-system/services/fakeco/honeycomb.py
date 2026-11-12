"""What concierge-api does in Honeycomb besides sending telemetry: a link to a trace, and a marker when a story starts.

Both are optional and best effort. They need HONEYCOMB_CONFIGURATION_KEY (a configuration key that may create markers); without it, or when
Honeycomb does not answer, the link is left out and no marker is made. The key is never logged.
"""
import logging, os, time

import httpx
from opentelemetry.instrumentation.utils import suppress_instrumentation

log = logging.getLogger("fakeco.honeycomb")
FORBIDDEN_ENVIRONMENTS = {"trading-system-app"}   # the real application's environment: nothing from this demo goes there
RETRY_S = 300
_info, _tried_at = None, 0.0


def _key():
    return os.environ.get("HONEYCOMB_CONFIGURATION_KEY", "").strip()


def _api():
    return os.environ.get("HONEYCOMB_API_URL", "https://api.honeycomb.io").rstrip("/")


def _ui():
    return os.environ.get("HONEYCOMB_UI_URL", "https://ui.eu1.honeycomb.io" if ".eu1." in _api() else "https://ui.honeycomb.io").rstrip("/")


async def _request(method, path, json=None):
    with suppress_instrumentation():   # no spans for calls to the telemetry vendor
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.request(method, _api() + path, json=json, headers={"X-Honeycomb-Team": _key()})
            r.raise_for_status()
            return r.json()


async def info():
    """{"team": slug, "environment": slug} of the configuration key, or None. The environment comes from the key, never from a setting."""
    global _info, _tried_at
    if _info or not _key() or time.monotonic() - _tried_at < RETRY_S and _tried_at:
        return _info
    _tried_at = time.monotonic()
    try:
        a = await _request("GET", "/1/auth")
        found = {"team": a["team"]["slug"], "environment": a["environment"]["slug"]}
    except Exception as e:
        log.warning("Honeycomb did not accept the configuration key (%s); no trace links or markers", type(e).__name__)
        return None
    if found["environment"].lower() in FORBIDDEN_ENVIRONMENTS:
        log.warning("the configuration key belongs to %s; this demo does not use that environment", found["environment"])
        return None
    _info = found
    return _info


async def trace_url():
    """A link template with {trace_id}, or None."""
    i = await info()
    return f"{_ui()}/{i['team']}/environments/{i['environment']}/trace?trace_id={{trace_id}}" if i else None


async def marker(message, kind, start, end=None):
    """A marker on every dataset of the environment. Returns True when Honeycomb took it."""
    if not await info():
        return False
    body = {"message": message[:200], "type": kind, "start_time": int(start)}
    if end:
        body["end_time"] = int(end)
    try:
        await _request("POST", "/1/markers/__all__", json=body)
        return True
    except Exception as e:
        log.warning("Honeycomb did not take the marker (%s)", type(e).__name__)
        return False
