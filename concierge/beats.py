"""Stories: scenarios that change traffic, outcomes, latency or eval scores for a while, to replay on any date.

A `Beat` is one change inside a time window. A story (`STORIES`) is a named set of beats at offsets from its own start, never calendar dates.
A run plays every story by default, each at random times (`begins`, `plan`); `--story NAME@TIME` plays one story once at a chosen time.
A run without stories (`--no-stories`) is baseline traffic: the normal outcome mix plus the runaway valuation conversations
(`RUNAWAY_PER_DAY`, not a story). Multipliers apply to the baseline; fields marked absolute replace it.
"""
import datetime as dt, random
from dataclasses import dataclass, field

from common.timeutil import MIN, parse_utc
from .catalog import RELEASES


@dataclass(frozen=True)
class Beat:
    name: str
    start: int
    end: int
    volume: float = 1.0                                   # conversation arrivals
    flows: dict = field(default_factory=dict)             # flow name -> weight of the first message of a flow
    outcomes: dict = field(default_factory=dict)          # outcome -> weight multiplier (only for `version` when it is set)
    version: str = None                                   # restrict `outcomes` to this app version
    tool_timeout: dict = field(default_factory=dict)      # tool -> probability that a call times out (absolute)
    tool_slow: dict = field(default_factory=dict)         # tool -> latency factor
    chat_slow: float = 1.0                                # model call latency
    hallucination: float = None                           # chance a direct answer is scored as unsupported (absolute)
    runaway: tuple = None                                 # (min, max) runaway valuation conversations per 24 h inside the window
    agent_bug: float = 0.0                                # probability that a get_portfolio_breakdown turn hits an unhandled exception in PortfolioSpecialist (absolute)
    bo_slow: dict = field(default_factory=dict)           # back office: "venue", "funding", "bank" or "network" -> latency factor
    bo_fail: dict = field(default_factory=dict)           # back office: "venue_timeout", "bank_down", "ach_return", "ledger_lock", "settle_fail" -> probability per attempt (absolute)
    stuck: tuple = ()                                     # back office: queues whose workers consume nothing until the beat ends (then they drain the backlog)
    ambient: dict = field(default_factory=dict)           # back office: queue -> factor on the messages that other channels put on it


RUNAWAY_PER_DAY = (5, 8)  # runaway valuation conversations per 24 h in every run, with or without --story: a failure mode that never goes away

ACTIVE = []  # the beats in force for this run; the CLI fills it from the stories (and --runaway)

HOUR, DAY = 60 * MIN, 24 * 60 * MIN
_TRADES_SLOW = dict(tool_timeout={"list_pending_trades": .25, "propose_trade_change": .25, "apply_trade_change": .25},
                    tool_slow={"list_pending_trades": 40, "propose_trade_change": 60, "apply_trade_change": 40})


@dataclass(frozen=True)
class Story:
    what: str
    parts: list              # (from_hour, to_hour, Beat fields): offsets in hours from the moment the story begins
    slot_days: int           # the clock is cut into slots of this many days; each slot holds `count` runs of the story
    count: tuple             # (min, max) times the story begins in one slot, drawn at random per slot
    hours: tuple = None      # (from, to) UTC hour of day at which it begins; None: any time of day
    weekdays: bool = False   # begins on a weekday only


# Stories: named scenarios to replay. Nothing here has a calendar date. A run plays every story by default, each at random times: a slot
# of `slot_days` days gets between count[0] and count[1] runs, on random days at a random time of day inside `hours`, so the number of repeats
# and the gaps between them vary. `--story NAME@TIME` plays one story once at a chosen time instead.
STORIES = {
    "rate-limit-afternoon": Story("The model provider rate-limits for 4 h: many calls get HTTP 429 and a retry, and model calls are slower.",
                                  [(0, 4, dict(outcomes={"provider_429_retry": 10}, chat_slow=1.8))], 7, (1, 3), hours=(19, 21)),
    "trades-service-slow": Story("trades-service is slow and times out for 2.5 h (list_pending_trades, propose_trade_change, apply_trade_change).",
                                 [(0, 2.5, _TRADES_SLOW)], 7, (1, 2), hours=(18, 19), weekdays=True),
    "market-sell-off": Story("A market sell-off at the open: 3 h of 2.4x the conversations, mostly portfolio, rebalance and trades.",
                             [(0, 3, dict(volume=2.4, flows={"portfolio": 2.5, "rebalance": 3, "trades": 1.5}))], 7, (1, 2), hours=(13, 14), weekdays=True),
    "busy-rebalance-morning": Story("A rate cut: 3 h of 1.8x the conversations, mostly portfolio and rebalance.",
                                    [(0, 3, dict(volume=1.8, flows={"portfolio": 1.8, "rebalance": 3}))], 14, (1, 2), hours=(12, 13), weekdays=True),
    "portfolio-service-timeouts": Story("portfolio-service times out on about half of its get_portfolio_breakdown calls for 7 h, and is slow.",
                                        [(0, 7, dict(tool_timeout={"get_portfolio_breakdown": .55}, tool_slow={"get_portfolio_breakdown": 12}))],
                                        7, (1, 2), hours=(15, 16), weekdays=True),
    "app-hangs-on-send": Story("The newest app release (the latest version in catalog.RELEASES when it begins) hangs on send: for 72 h its users "
                               "cancel the call 10 times as often.", [(0, 72, dict(outcomes={"abandoned": 10}, version="latest"))], 14, (1, 1)),
    "prompt-change-lowers-quality": Story("A prompt change makes the Concierge answer without the tools and score as unsupported for 48 h.",
                                          [(0, 48, dict(hallucination=.4))], 14, (1, 1), hours=(14, 15), weekdays=True),
    "portfolio-specialist-totals-bug": Story("A PortfolioSpecialist release totals positions wrongly: for 11 h 10% of the get_portfolio_breakdown turns hit an "
                                             "unhandled exception in the agent's own code, then a partial fix halves that for 24 h.",
                                             [(0, 11, dict(agent_bug=.1)), (11, 35, dict(agent_bug=.05))], 14, (1, 1), hours=(16, 17), weekdays=True),
    # back office (issue #35): the queues, workers and venues behind the confirm tools
    "payday-sweep-burst": Story("Payday: 30 min with 60 times the usual balance changes, and the card network's program-limit check is 10 times slower. The one sweep worker cannot keep up, so the sweeps queue backs up (queue.wait_ms climbs to minutes) and drains.",
                                [(0, .5, dict(ambient={"sweeps": 60}, bo_slow={"network": 10}))], 14, (1, 1), hours=(13, 15), weekdays=True),
    "venue-slow-afternoon": Story("The trading venue answers 15 times slower for 2 h and times out on 25% of orders. Selling securities to fund a card purchase is slow too, so the authorization runs out of its 3 s budget and declines (51).",
                                  [(0, 2, dict(bo_slow={"venue": 15, "funding": 3}, bo_fail={"venue_timeout": .25}))], 7, (1, 1), hours=(17, 19), weekdays=True),
    "sweep-worker-stuck": Story("The sweep worker is stuck for 90 min: nothing is swept and the sweeps queue backs up, then it drains. Wallets stay under their floor, so more card purchases need funding (and the money-market fund is empty).",
                                [(0, 1.5, dict(stuck=("sweeps",)))], 14, (1, 1), hours=(14, 18), weekdays=True),
    "bank-outage-ach-returns": Story("The partner bank is down for 2 h (80% of ACH submissions fail, are retried and some go to the dead-letter queue), then 2 h of ACH returns.",
                                     [(0, 2, dict(bo_fail={"bank_down": .8})), (2, 4, dict(bo_fail={"ach_return": .15}))], 14, (1, 1), hours=(14, 17), weekdays=True),
    "settlement-fails-spike": Story("The 8 p.m. Eastern settlement run has many failed deliveries (25% of its chunks) and buy-ins.",
                                    [(0, 6, dict(bo_fail={"settle_fail": .25}))], 14, (1, 1), hours=(20, 22), weekdays=True),
}


def length(name):
    """Hours from the start of the story to the end of its last beat."""
    return max(hi for _, hi, _ in STORIES[name].parts)


def play(name, at, stretch=1.0):
    """The beats of story `name` when it begins at `at` (epoch ns). stretch: every offset times this (a showcase squeezes the story to fit)."""
    out = []
    for lo, hi, kw in STORIES[name].parts:
        kw = dict(kw)
        if kw.get("version") == "latest":
            kw["version"] = [v for v, day in RELEASES if parse_utc(day) <= at][-1]  # RELEASES starts in 2000
        out.append(Beat(name, at + int(lo * HOUR * stretch), at + int(hi * HOUR * stretch), **kw))
    return out


APART = HOUR  # two different stories do not begin within this long of each other; each story also has its own hours of the day


def _raw(name, seed, lo, hi):
    """Every begin of story `name` from lo to hi (epoch ns), before the spacing rules. A slot of slot_days days gets count[0]..count[1] runs on
    distinct days (weekdays only if the story says so), each at a random time of day inside the story's hours. Depends only on seed and clock."""
    st, slot = STORIES[name], STORIES[name].slot_days * DAY
    out = []
    for k in range(lo // slot - 1, hi // slot + 1):
        rng = random.Random(f"{seed}:{name}:{k}")
        days = [d for d in range(st.slot_days) if not st.weekdays or dt.datetime.fromtimestamp((k * slot + d * DAY) / 1e9, dt.timezone.utc).weekday() < 5]
        h = st.hours or (0, 24)
        out += [k * slot + d * DAY + int(rng.uniform(*h) * HOUR) for d in sorted(rng.sample(days, min(rng.randint(*st.count), len(days))))]
    return [t for t in sorted(out) if lo <= t < hi]


def begins(name, seed, lo, hi):
    """When story `name` begins (epoch ns, sorted) for a run of the window from lo to hi: the begins whose beats reach into the window.
    The random times come from _raw. A begin is dropped when the same story began earlier and has not ended, or when a story that comes earlier
    in STORIES begins within APART of it. Each rule looks only at raw begins near the time, so the answer for a time is the same for every
    window: the day-by-day runs of a backfill agree, and a story that begins on day 3 and runs into day 4 is on day 4 too."""
    reach = int(length(name) * HOUR)
    mine = _raw(name, seed, lo - 2 * reach, hi)
    senior = [u for other in list(STORIES)[:list(STORIES).index(name)] for u in _raw(other, seed, lo - reach - APART, hi + APART)]
    keep = [t for t in mine if not any(t - reach < s < t for s in mine) and not any(abs(u - t) < APART for u in senior)]
    return [t for t in keep if t + reach > lo]


SHOWCASE_FILL = .75      # share of a showcase window that the stories fill; the rest is random gaps between them
SHOWCASE_FLOOR = 2 * MIN  # no story is squeezed below this, so the short ones stay visible in a short window
SHOWCASE_LONG_SHARE = 1 / 6  # real-length mode: the least share of the window the stories above the limit get
SHOWCASE_CAP_H = 8        # a story longer than this (the 72 h, 48 h and 35 h ones) takes the room of 8 h when the window is shared out, so the short stories get more of it


def _real_length_durations(order, keep_h, window):
    """How long each story plays when stories of `keep_h` hours or less keep their real length (see showcase). The long stories get what the short ones
    leave of the window, at least SHOWCASE_LONG_SHARE of it, with one common factor, so their ratios stay. If the short ones do not fit the rest, they
    share one factor too (that is the case with all the stories in a day: together the short ones are longer than 24 h)."""
    short = [n for n in order if length(n) <= keep_h]
    long_ = [n for n in order if n not in short]
    short_real, long_real = sum(length(n) * HOUR for n in short), sum(length(n) * HOUR for n in long_)
    long_room = min(long_real, max(window - short_real, SHOWCASE_LONG_SHARE * window)) if long_ else 0
    ks = min(1.0, (window - long_room) / short_real) if short else 1.0
    kl = long_room / long_real if long_ else 1.0
    dur = {n: max(SHOWCASE_FLOOR, (ks if n in short else kl) * length(n) * HOUR) for n in order}
    if sum(dur.values()) > window:
        raise ValueError(f"the window is too short for {len(order)} stories (each takes at least {SHOWCASE_FLOOR // MIN} min)")
    return dur


def showcase(names, seed, lo, hi, real_up_to_h=None):
    """Every story in `names` once, one after another over the window from lo to hi, for a short run that shows them all. The window sets the
    scale: one factor k (at most 1: a long window gives room, it does not stretch a story) shrinks every story (all offsets, so a two-phase story keeps its proportions), chosen so the stories fill
    SHOWCASE_FILL of the window. A story longer than SHOWCASE_CAP_H counts as SHOWCASE_CAP_H hours there, so a 72 h story is only 16 times as long as a 30 min one, not 144 times. A story is never shorter than SHOWCASE_FLOOR; if that is needed, the
    others give up the time. A day of window shows far more of each arc than an hour does. The order is shuffled by the seed and the rest of
    the window is split into random gaps. Returns (name, begin, stretch) in time order; play(name, begin, stretch) gives the beats.
    real_up_to_h (for a window of a day): stories of that many hours or less play at real length and only the longer ones are scaled
    (_real_length_durations); the stories then fill the whole window, so there are no gaps."""
    rng = random.Random(f"{seed}:showcase")
    order = list(names)
    rng.shuffle(order)
    if real_up_to_h is None:
        real = {n: min(length(n), SHOWCASE_CAP_H) * HOUR for n in order}   # what a story takes of the window before it is shrunk
        budget, floored = SHOWCASE_FILL * (hi - lo), set()
        while True:
            k = min(1.0, (budget - len(floored) * SHOWCASE_FLOOR) / sum(real[n] for n in order if n not in floored))   # never longer than the real story
            more = {n for n in order if n not in floored and k * real[n] < SHOWCASE_FLOOR}
            if not more:
                break
            floored |= more
        dur = {n: SHOWCASE_FLOOR if n in floored else k * real[n] for n in order}
    else:
        dur = _real_length_durations(order, real_up_to_h, hi - lo)
    cuts = sorted(rng.random() for _ in order)                    # the free time, split into len(order) gaps (one before each story)
    free = (hi - lo) - sum(dur.values())
    gaps = [(c - p) * free for p, c in zip([0] + cuts[:-1], cuts)]
    out, t = [], lo
    for n, g in zip(order, gaps):
        t += int(g)
        out.append((n, t, dur[n] / (length(n) * HOUR)))    # the stretch is against the story's true length: its offsets are squeezed more when it was capped
        t += int(dur[n])
    return out


def plan(specs, seed, lo, hi):
    """The stories a run plays, as (name, begin) sorted by begin. `specs`: None for every story, or a list of 'NAME' (that story at random
    times) and 'NAME@TIME' (that story once at TIME; outside lo..hi it has no effect)."""
    out = []
    for spec in (list(STORIES) if specs is None else specs):
        name, _, when = spec.partition("@")
        if name not in STORIES:
            raise SystemExit(f"Unknown story {name!r}. Known stories: {', '.join(STORIES)}")
        out += [(name, parse_utc(when))] if when else [(name, t) for t in begins(name, seed, lo, hi)]
    return sorted(out, key=lambda x: x[1])


def _at(t): return [b for b in ACTIVE if b.start <= t < b.end]


def story_at(t):
    """The name of the story in force at time t (its first beat in force), or None. The --runaway trial is no story."""
    return next((b.name for b in _at(t) if b.name in STORIES), None)


def volume(t):
    f = 1.0
    for b in _at(t):
        f *= b.volume
    return f


def flow_weights(t, weights):
    out = dict(weights)
    for b in _at(t):
        for k, f in b.flows.items():
            out[k] *= f
    return out


def outcome_weights(t, version, base):
    """base: list of (outcome, weight). Returns the weights for a conversation on `version` at time t."""
    w = dict(base)
    for b in _at(t):
        if b.version in (None, version):
            for o, f in b.outcomes.items():
                w[o] *= f
    return w


def tool_timeout(t, tool):
    """Chance that a call to `tool` times out at time t, on top of the baseline outcomes."""
    return max((b.tool_timeout.get(tool, 0) for b in _at(t)), default=0)


def agent_bug(t):
    """Chance that a portfolio turn at time t fails on a bug in the PortfolioSpecialist code (not in a dependency), on top of the baseline outcomes."""
    return max((b.agent_bug for b in _at(t)), default=0)


def tool_slow(t, tool):
    f = 1.0
    for b in _at(t):
        f *= b.tool_slow.get(tool, 1)
    return f


def chat_slow(t):
    f = 1.0
    for b in _at(t):
        f *= b.chat_slow
    return f


def hallucination(t, default):
    return next((b.hallucination for b in _at(t) if b.hallucination is not None), default)


def bo_slow(t, key):
    f = 1.0
    for b in _at(t):
        f *= b.bo_slow.get(key, 1)
    return f


def bo_fail(t, key, default):
    """Chance that an attempt of a back-office operation fails in the way `key` names, at time t."""
    return max([default] + [b.bo_fail[key] for b in _at(t) if key in b.bo_fail])


def stuck_until(t, queue):
    """When the workers of `queue` are back, if they are stuck at time t; else None."""
    return max((b.end for b in _at(t) if queue in b.stuck), default=None)


def ambient(t, queue):
    f = 1.0
    for b in _at(t):
        f *= b.ambient.get(queue, 1)
    return f


def runaway_per_day(t):
    """(min, max) runaway valuation conversations per 24 h at time t: the normal rate, RUNAWAY_PER_DAY, unless a beat sets another
    (--runaway does; (0, 0) switches them off)."""
    return next((b.runaway for b in _at(t) if b.runaway), RUNAWAY_PER_DAY)
