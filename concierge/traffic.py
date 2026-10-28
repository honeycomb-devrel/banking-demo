"""When conversations start (weekday/weekend level, Eastern daytime shape, noise) and the generation entry point."""
import collections, datetime as dt, math
from zoneinfo import ZoneInfo

from common.timeutil import MIN
from . import backoffice, beats
from .catalog import DB_OUTLIVE_S
from .conversation import build_conv
from .customers import make_customers
from .runtime import BO, LOGS, R, SPANS, reset_providers


def hour_weights():
    w = [.1, .06, .04, .03, .04, .1, .3, .6, .9, 1.0, 1.0, .95, .85, .9, 1.0, .95, .9, .85, .8, .7, .5, .35, .25, .15]
    return [x / sum(w) for x in w]  # US Eastern hour of day: daytime peak, lunch dip


def usable_end(endt):
    """The last moment a conversation may start before a window ends: it needs 15 min to finish, and the DB query of a timed-out tool call
    keeps running for up to DB_OUTLIVE_S[1] s after that."""
    return endt - 15 * MIN - DB_OUTLIVE_S[1] * 10**9


def schedule(start, endt, per_day, slot=10 * MIN, flat=False):
    """Conversation start times: weekday/weekend level, Eastern daytime shape, day-to-day noise, Poisson counts per `slot`.
    flat: no daytime shape (every hour as busy as the peak hour), for showcase runs of an hour or two."""
    et, hw, out = ZoneInfo("America/New_York"), hour_weights(), []
    day_f = {}
    t = start
    while t + slot <= usable_end(endt):  # a conversation starts up to one slot after t; leave room for it to finish, and for a DB query that outlives a timed-out tool
        local = dt.datetime.fromtimestamp(t / 1e9, et)
        key = local.date()
        if key not in day_f:
            level = {5: .55, 6: .5, 0: 1.05, 4: .9}.get(key.weekday(), 1.0)
            day_f[key] = 1.0 if flat else level * math.exp(R.gauss(0, .12))
        lam = per_day * day_f[key] * (max(hw) if flat else hw[local.hour]) / (60 * MIN / slot) * beats.volume(t + slot // 2)
        n = max(0, round(R.gauss(lam, math.sqrt(lam)))) if lam > 20 else sum(1 for _ in range(60) if R.random() < lam / 60)
        out += [t + R.randrange(slot) for _ in range(n)]
        t += slot
    return sorted(out)


def runaway_picks(times, start, endt, at_least_one=False):
    """Indexes into `times` (conversation start times) of the conversations that get a runaway valuation request. Per 24 h block from
    `start` (a backfill day) the beat's count of conversations is drawn at random, so the runaway turns are spread over the day and fall
    inside ordinary conversations. A shorter window gets a share of the count."""
    picks, day = set(), 24 * 60 * MIN
    for lo in range(start, endt, day):
        hi = min(lo + day, endt)
        rng = beats.runaway_per_day(lo)
        inside = [i for i, t in enumerate(times) if lo <= t < hi]
        if rng and inside:
            n = round(R.randint(*rng) * (hi - lo) / day)
            picks |= set(R.sample(inside, min(len(inside), max(1, n) if at_least_one and rng[1] > 0 else n)))
    return picks


ET = ZoneInfo("America/New_York")
MAX_PER_CUSTOMER = 25  # default ceiling: conversations one customer starts in a day (Eastern); nobody has more


class TooFewCustomers(ValueError): pass


def local_day(t): return dt.datetime.fromtimestamp(t / 1e9, ET).date()


def generate(start, endt, per_day, seed, ncust=300, min_turns=0, pool_seed=None, showcase=False, back_office=True, daytime=False, max_per_customer=MAX_PER_CUSTOMER):
    """pool_seed picks the customers (default: seed), so runs for different days can share the same people.
    showcase: a short window of even, dense traffic (1 min slots, no daytime shape), see beats.showcase. daytime: keep the daytime shape in a showcase (for a window of a day).
    max_per_customer: a customer who has started this many conversations on a day is left out of the draw for the rest of the day, like one who is busy.
    back_office: also build the traces behind the confirm tools and around the card account (backoffice.py). They draw from BO, never from R."""
    R.seed(seed if pool_seed is None else pool_seed)
    BO.seed(f"backoffice:{seed}")
    backoffice.LAST = None
    reset_providers()
    SPANS.clear(); LOGS.clear()
    customers = make_customers(ncust)
    if pool_seed is not None:
        R.seed(seed)
    slots = (MIN, not daytime) if showcase else ()
    times = schedule(start, endt, per_day, *slots)
    convs = []
    while True:
        picks = runaway_picks(times, start, endt, at_least_one=showcase)
        per_local_day = collections.Counter(map(local_day, times))
        for day, n in per_local_day.items():
            if n > ncust * max_per_customer:
                raise TooFewCustomers(f"{n} conversations on {day} do not fit {ncust} customers at {max_per_customer} a day at most. Use at least {-(-n // max_per_customer)} "
                                 f"customers (--customers), a higher --max-per-customer, or a lower --per-day.")
        busy = {}  # customer id -> end of the customer's latest conversation; nobody starts a conversation while another one of theirs is running
        started = collections.Counter()  # (day, customer id) -> conversations started
        for i, ts in enumerate(times):
            day = local_day(ts)
            free = [x for x in customers if busy.get(x["id"], 0) <= ts and started[day, x["id"]] < max_per_customer]
            if not free:
                continue
            c = R.choices(free, [x["habit"] for x in free])[0]
            convs.append(build_conv(c, ts, i in picks))
            busy[c["id"]] = convs[-1]["turns"][-1][1]
            started[day, c["id"]] += 1
        if sum(len(v["turns"]) for v in convs) >= min_turns:
            if back_office:
                backoffice.run(customers, convs, start, endt, per_day)
            return convs
        times = schedule(start, endt, per_day, *slots)  # self-test only: keep going until enough turns

