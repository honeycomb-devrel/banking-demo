"""When conversations start (weekday/weekend level, Eastern daytime shape, noise) and the generation entry point."""
import datetime as dt, math
from zoneinfo import ZoneInfo

from common.timeutil import MIN
from . import beats
from .catalog import RUNAWAY_FLOW
from .conversation import build_conv
from .customers import make_customers
from .runtime import LOGS, R, SPANS, reset_providers


def hour_weights():
    w = [.1, .06, .04, .03, .04, .1, .3, .6, .9, 1.0, 1.0, .95, .85, .9, 1.0, .95, .9, .85, .8, .7, .5, .35, .25, .15]
    return [x / sum(w) for x in w]  # US Eastern hour of day: daytime peak, lunch dip


def schedule(start, endt, per_day):
    """Conversation start times: weekday/weekend level, Eastern daytime shape, day-to-day noise, Poisson counts per 10 min."""
    et, hw, out, slot = ZoneInfo("America/New_York"), hour_weights(), [], 10 * MIN
    day_f = {}
    t = start
    while t < endt - 15 * MIN:  # leave room for the last conversation to finish inside the window
        local = dt.datetime.fromtimestamp(t / 1e9, et)
        key = local.date()
        if key not in day_f:
            level = {5: .55, 6: .5, 0: 1.05, 4: .9}.get(key.weekday(), 1.0)
            day_f[key] = level * math.exp(R.gauss(0, .12))
        lam = per_day * day_f[key] * hw[local.hour] / 6 * beats.volume(t + slot // 2)
        n = max(0, round(R.gauss(lam, math.sqrt(lam)))) if lam > 20 else sum(1 for _ in range(60) if R.random() < lam / 60)
        out += [t + R.randrange(slot) for _ in range(n)]
        t += slot
    return sorted(out)


def runaway_times(start, endt):
    """Start times of the runaway conversations: per 24 h block from `start` (a backfill day), the beat's count at random times
    spread over the block. A shorter window gets a share of the count. The last 15 min are left free, as in schedule()."""
    out, day = [], 24 * 60 * MIN
    for lo in range(start, endt, day):
        hi = min(lo + day, endt)
        rng = beats.runaway_per_day(lo)
        if rng:
            n = round(R.randint(*rng) * (hi - lo) / day)
            out += [R.randrange(lo, max(lo + 1, hi - 15 * MIN)) for _ in range(n)]
    return sorted(out)


def plan_times(start, endt, per_day):
    """(start time, scenario) of every conversation, sorted: the normal arrivals (scenario None) and the runaway ones."""
    return sorted([(t, None) for t in schedule(start, endt, per_day)] + [(t, RUNAWAY_FLOW) for t in runaway_times(start, endt)], key=lambda x: x[0])


def generate(start, endt, per_day, seed, ncust=300, min_turns=0, pool_seed=None):
    """pool_seed picks the customers (default: seed), so runs for different days can share the same people."""
    R.seed(seed if pool_seed is None else pool_seed)
    reset_providers()
    SPANS.clear(); LOGS.clear()
    customers = make_customers(ncust)
    if pool_seed is not None:
        R.seed(seed)
    times = plan_times(start, endt, per_day)
    convs = []
    while True:
        for ts, scenario in times:
            c = R.choices(customers, [x["habit"] for x in customers])[0]
            convs.append(build_conv(c, ts, scenario))
        if sum(len(v["turns"]) for v in convs) >= min_turns:
            return convs
        times = plan_times(start, endt, per_day)  # self-test only: keep going until enough turns

