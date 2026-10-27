"""When conversations start (weekday/weekend level, Eastern daytime shape, noise) and the generation entry point."""
import datetime as dt, math
from zoneinfo import ZoneInfo

from common.timeutil import MIN
from . import beats
from .catalog import DB_OUTLIVE_S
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
    while t + slot <= endt - 15 * MIN - DB_OUTLIVE_S[1] * 10**9:  # a conversation starts up to one slot after t; leave room for it to finish, and for a DB query that outlives a timed-out tool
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


def runaway_picks(times, start, endt):
    """Indexes into `times` (conversation start times) of the conversations that get a runaway valuation request. Per 24 h block from
    `start` (a backfill day) the beat's count of conversations is drawn at random, so the runaway turns are spread over the day and fall
    inside ordinary conversations. A shorter window gets a share of the count."""
    picks, day = set(), 24 * 60 * MIN
    for lo in range(start, endt, day):
        hi = min(lo + day, endt)
        rng = beats.runaway_per_day(lo)
        inside = [i for i, t in enumerate(times) if lo <= t < hi]
        if rng and inside:
            picks |= set(R.sample(inside, min(len(inside), round(R.randint(*rng) * (hi - lo) / day))))
    return picks


def generate(start, endt, per_day, seed, ncust=300, min_turns=0, pool_seed=None):
    """pool_seed picks the customers (default: seed), so runs for different days can share the same people."""
    R.seed(seed if pool_seed is None else pool_seed)
    reset_providers()
    SPANS.clear(); LOGS.clear()
    customers = make_customers(ncust)
    if pool_seed is not None:
        R.seed(seed)
    times = schedule(start, endt, per_day)
    convs = []
    while True:
        picks = runaway_picks(times, start, endt)
        busy = {}  # customer id -> end of the customer's latest conversation; nobody starts a conversation while another one of theirs is running
        for i, ts in enumerate(times):
            free = [x for x in customers if busy.get(x["id"], 0) <= ts]
            if not free:
                continue
            c = R.choices(free, [x["habit"] for x in free])[0]
            convs.append(build_conv(c, ts, i in picks))
            busy[c["id"]] = convs[-1]["turns"][-1][1]
        if sum(len(v["turns"]) for v in convs) >= min_turns:
            return convs
        times = schedule(start, endt, per_day)  # self-test only: keep going until enough turns

