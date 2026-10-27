"""Story beats: time windows in which traffic, outcomes, latency or eval scores deviate from the normal baseline.

`ACTIVE` is empty by default, so a run without `--story` is baseline traffic: the normal outcome mix plus the runaway valuation conversations (`RUNAWAY_PER_DAY`, not a beat). `STORY` is the two-week story used for the
demo backfill: the month 2026-08-21 .. 2026-09-22 and the two weeks 2026-09-22 .. 2026-10-06 and the days 2026-10-13 .. 10-21. Every beat is gated by its time window. Multipliers apply to the baseline; fields marked absolute replace it.
"""
from dataclasses import dataclass, field

from common.timeutil import parse_utc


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


def B(name, start, end, **kw): return Beat(name, parse_utc(start), parse_utc(end), **kw)


RUNAWAY_PER_DAY = (5, 8)  # runaway valuation conversations per 24 h in every run, with or without --story: a failure mode that never goes away

ACTIVE = []  # the beats in force for this run; the CLI fills it from --story

STORY = [
    # 2026-08-21 .. 2026-09-22: every scenario once or twice, on weekdays, with the runaway valuations on every day up to 10-20. Every customer is on 0.0.9-demo.
    B("provider rate-limit afternoon", "2026-08-26T17:00Z", "2026-08-26T21:00Z",
      outcomes={"provider_429_retry": 10}, chat_slow=1.8),
    B("trades-service slow", "2026-08-28T18:00Z", "2026-08-28T20:30Z",
      tool_timeout={"list_pending_trades": .25, "propose_trade_change": .25, "apply_trade_change": .25},
      tool_slow={"list_pending_trades": 40, "propose_trade_change": 60, "apply_trade_change": 40}),
    B("market sell-off at the open", "2026-08-31T13:30Z", "2026-08-31T16:30Z",
      volume=2.4, flows={"portfolio": 2.5, "rebalance": 3, "trades": 1.5}),
    B("portfolio-service timeouts", "2026-09-03T15:00Z", "2026-09-03T22:00Z",
      tool_timeout={"get_portfolio_breakdown": .55}, tool_slow={"get_portfolio_breakdown": 12}),
    B("app 0.0.9 hangs on send", "2026-09-09T00:00Z", "2026-09-14T04:00Z",
      outcomes={"abandoned": 10}, version="0.0.9-demo"),
    B("prompt change lowers answer quality", "2026-09-16T14:00Z", "2026-09-19T13:00Z", hallucination=.4),
    B("rate cut: busy rebalance morning", "2026-09-17T13:30Z", "2026-09-17T16:30Z",
      volume=1.8, flows={"portfolio": 1.8, "rebalance": 3}),
    # 2026-09-22 .. 2026-10-06
    B("provider rate-limit afternoon", "2026-09-24T18:00Z", "2026-09-24T22:00Z",
      outcomes={"provider_429_retry": 10}, chat_slow=1.8),
    B("market sell-off at the open", "2026-09-28T13:30Z", "2026-09-28T16:30Z",
      volume=2.4, flows={"portfolio": 2.5, "rebalance": 3, "trades": 1.5}),
    B("portfolio-service timeouts", "2026-09-30T15:00Z", "2026-09-30T22:00Z",
      tool_timeout={"get_portfolio_breakdown": .55}, tool_slow={"get_portfolio_breakdown": 12}),
    B("app 0.1.0 hangs on send", "2026-10-01T00:00Z", "2026-10-06T04:00Z",
      outcomes={"abandoned": 10}, version="0.1.0-demo"),
    B("prompt change lowers answer quality", "2026-10-02T14:00Z", "2026-10-05T13:00Z", hallucination=.4),
    B("trades-service slow", "2026-10-05T18:00Z", "2026-10-05T20:30Z",
      tool_timeout={"list_pending_trades": .25, "propose_trade_change": .25, "apply_trade_change": .25},
      tool_slow={"list_pending_trades": 40, "propose_trade_change": 60, "apply_trade_change": 40}),
    # 2026-10-13 .. 2026-10-20: one week with every story (the week the demo sends last)
    B("provider rate-limit afternoon", "2026-10-13T18:00Z", "2026-10-13T22:00Z",
      outcomes={"provider_429_retry": 10}, chat_slow=1.8),
    B("rate cut: busy rebalance morning", "2026-10-14T13:30Z", "2026-10-14T16:30Z",
      volume=1.8, flows={"portfolio": 1.8, "rebalance": 3}),
    B("portfolio-service timeouts", "2026-10-15T15:00Z", "2026-10-15T22:00Z",
      tool_timeout={"get_portfolio_breakdown": .55}, tool_slow={"get_portfolio_breakdown": 12}),
    B("trades-service slow", "2026-10-16T18:00Z", "2026-10-16T20:30Z",
      tool_timeout={"list_pending_trades": .25, "propose_trade_change": .25, "apply_trade_change": .25},
      tool_slow={"list_pending_trades": 40, "propose_trade_change": 60, "apply_trade_change": 40}),
    B("app 0.2.0 hangs on send", "2026-10-16T00:00Z", "2026-10-19T04:00Z",
      outcomes={"abandoned": 10}, version="0.2.0-demo"),
    B("prompt change lowers answer quality", "2026-10-17T14:00Z", "2026-10-19T13:00Z", hallucination=.4),
    B("market sell-off at the open", "2026-10-19T13:30Z", "2026-10-19T16:30Z",
      volume=2.4, flows={"portfolio": 2.5, "rebalance": 3, "trades": 1.5}),
    # a portfolio-specialist release (17:00Z, 1 p.m. Eastern) totals positions wrongly for some customers; a partial fix at the start of 2026-10-20 halves the hit rate
    B("portfolio specialist release with a totals bug", "2026-10-19T17:00Z", "2026-10-20T04:00Z", agent_bug=.1),
    # the send day, 2026-10-20: about 2-3 conversations hit it
    B("portfolio specialist release with a totals bug, day 2", "2026-10-20T04:00Z", "2026-10-21T04:00Z", agent_bug=.05),
]


def _at(t): return [b for b in ACTIVE if b.start <= t < b.end]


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


def runaway_per_day(t):
    """(min, max) runaway valuation conversations per 24 h at time t: the normal rate, RUNAWAY_PER_DAY, unless a beat sets another
    (--runaway does; (0, 0) switches them off)."""
    return next((b.runaway for b in _at(t) if b.runaway), RUNAWAY_PER_DAY)
