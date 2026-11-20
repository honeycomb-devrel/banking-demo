"""What concierge-api does in Honeycomb besides sending telemetry: a link to a trace, and a marker when a story starts.

Both are optional and best effort. They need HONEYCOMB_CONFIGURATION_KEY (a configuration key that may create markers); without it, or when
Honeycomb does not answer, the link is left out and no marker is made. With HONEYCOMB_DOGFOOD_CONFIGURATION_KEY each marker also goes to
Honeycomb US Dogfood; without it nothing goes there. The link always points at the first environment. The keys are never logged.
"""
import logging, os, time

import httpx
from opentelemetry.instrumentation.utils import suppress_instrumentation

log = logging.getLogger("fakeco.honeycomb")
FORBIDDEN_ENVIRONMENTS = {"trading-system-app"}   # the real application's environment: nothing from this demo goes there
RETRY_S = 300
DOGFOOD_API = "https://api-dogfood.honeycomb.io"
_info, _tried_at = {}, {}   # per target name


def _targets():
    """(name, API URL, configuration key) of every destination that has a key."""
    found = [("main", os.environ.get("HONEYCOMB_API_URL", "https://api.honeycomb.io").rstrip("/"), os.environ.get("HONEYCOMB_CONFIGURATION_KEY", "").strip()),
             ("dogfood", DOGFOOD_API, os.environ.get("HONEYCOMB_DOGFOOD_CONFIGURATION_KEY", "").strip())]
    return [t for t in found if t[2]]


def _ui(api):
    return os.environ.get("HONEYCOMB_UI_URL", "https://ui.eu1.honeycomb.io" if ".eu1." in api else "https://ui.honeycomb.io").rstrip("/")


async def _request(target, method, path, json=None):
    _, api, key = target
    with suppress_instrumentation():   # no spans for calls to the telemetry vendor
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.request(method, api + path, json=json, headers={"X-Honeycomb-Team": key})
            r.raise_for_status()
            return r.json()


async def info(target):
    """{"team": slug, "environment": slug} of the target's configuration key, or None. The environment comes from the key, never from a setting."""
    name = target[0]
    if _info.get(name) or time.monotonic() - _tried_at.get(name, 0) < RETRY_S and name in _tried_at:
        return _info.get(name)
    _tried_at[name] = time.monotonic()
    try:
        a = await _request(target, "GET", "/1/auth")
        found = {"team": a["team"]["slug"], "environment": a["environment"]["slug"]}
    except Exception as e:
        log.warning("Honeycomb (%s) did not accept the configuration key (%s); no trace links or markers there", name, type(e).__name__)
        return None
    if found["environment"].lower() in FORBIDDEN_ENVIRONMENTS:
        log.warning("the %s configuration key belongs to %s; this demo does not use that environment", name, found["environment"])
        return None
    _info[name] = found
    return found


async def trace_url():
    """A link template with {trace_id} into the main environment, or None."""
    main = [t for t in _targets() if t[0] == "main"]
    i = main and await info(main[0])
    return f"{_ui(main[0][1])}/{i['team']}/environments/{i['environment']}/trace?trace_id={{trace_id}}" if i else None


async def marker(message, kind, start, end=None):
    """A marker on every dataset of each environment that has a configuration key. Returns True when every one of them took it."""
    body = {"message": message[:200], "type": kind, "start_time": int(start)}
    if end:
        body["end_time"] = int(end)
    targets, ok = _targets(), True
    for t in targets:
        if not await info(t):
            ok = False
            continue
        try:
            await _request(t, "POST", "/1/markers/__all__", json=body)
        except Exception as e:
            log.warning("Honeycomb (%s) did not take the marker (%s)", t[0], type(e).__name__)
            ok = False
    return ok and bool(targets)


if __name__ == "__main__":
    # python -m fakeco.honeycomb <type> <message> [start epoch seconds]: a marker from now (or start) to now; scripts/deploy-to-box.sh runs it in concierge-api
    import asyncio, sys
    logging.basicConfig()
    kind, message, *start = sys.argv[1:]
    now = time.time()
    took = asyncio.run(marker(message, kind, float(start[0]) if start else now, now if start else None))
    print("marker made" if took else "no marker (no configuration key, or Honeycomb did not take it)")
