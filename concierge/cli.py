"""Command line for the Concierge simulator: build, check, report, and optionally send."""
import argparse, secrets
from collections import Counter
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

from common import env, guards, runlog
from common.send import SendError, send_all
from common.timeutil import MIN, fmt_utc, parse_utc
from . import beats, runtime
from .catalog import AGENT_BUG_OUTCOME, CONTEXT_LIMIT_TOKENS, OVERFLOW_ERROR
from .customers import MAX_CUSTOMERS
from .runtime import LOGS, SPANS
from .traffic import generate
from .validate import collect, validate


def report(convs, spans, start, endt):
    print(f"\nconversations: {len(convs)}  turns: {sum(len(c['turns']) for c in convs)}  spans: {len(spans)}  log records: {len(LOGS.get_finished_logs())}")
    print("spans by service:", dict(Counter(s['svc'] for s in spans).most_common()))
    print("turn outcomes:", dict(Counter(t[4] for c in convs for t in c['turns']).most_common()))
    print("conversations per day (UTC):", dict(sorted(Counter(fmt_utc(c['turns'][0][0])[:10] for c in convs).items())))
    runaway = [c for c in convs if "runaway" in c]
    if runaway:
        print("runaway valuation turns per day (UTC):", dict(sorted(Counter(fmt_utc(c['runaway']['start'])[:10] for c in runaway).items())))
    allt = [t for c in convs for t in c["turns"]]
    print(f"distinct user messages: {len({t[5] for t in allt})}/{len(allt)}   distinct answers: {len({t[6] for t in allt if t[6]})}/{len([t for t in allt if t[6]])}")
    print("\nfirst 20 conversations (turn, start, intent, input, outcome, duration):")
    for c in convs[:20]:
        cu = c["cust"]
        print(f"- {c['id'][:8]} {cu['name']}, {cu['device'][1]}, {c['conn']}")
        for i, (s, e, intent, kind, o, user, _) in enumerate(c["turns"], 1):
            print(f"    t{i} {fmt_utc(s)[11:]} {intent:<18} {kind:<4} {o:<24} {(e - s) / 1e9:5.1f}s  {user[:48]!r}")


def report_runaway(convs):
    """Each conversation with a runaway valuation turn: its asset count, the model calls before the overflow and how the input tokens grew."""
    runaway = [c for c in convs if "runaway" in c]
    if not runaway:
        return
    print(f"\nconversations with a runaway valuation turn (context limit {CONTEXT_LIMIT_TOKENS:,} tokens):")
    for c in runaway:
        r = c["runaway"]; s, e = r["start"], r["end"]
        toks = r["input_tokens"]
        print(f"- {c['id'][:8]} {c['cust']['name']:<18} {fmt_utc(s)[5:16]}  turn {r['turn'] + 1}/{len(c['turns'])}  assets {r['assets']:>3}  model calls {r['calls']:>2}  tool calls {r['tool_calls']:>3}  "
              f"input tokens {toks[0]:,} -> {toks[len(toks) // 2]:,} -> {toks[-1]:,}  {c['turns'][r['turn']][4]}: specialist {OVERFLOW_ERROR}, Concierge answered  {(e - s) / 1e9:.0f}s")


def report_agent_bug(convs):
    """Each conversation with a turn that hit a bug in the PortfolioSpecialist code."""
    hits = [(c, i, t) for c in convs for i, t in enumerate(c["turns"]) if t[4] == AGENT_BUG_OUTCOME]
    if hits:
        print(f"\nconversations with an agent bug in PortfolioSpecialist ({len(hits)}):")
        for c, i, t in hits:
            print(f"- {c['id'][:8]} {c['cust']['name']:<18} {fmt_utc(t[0])[5:16]}  turn {i + 1}/{len(c['turns'])}  {(t[1] - t[0]) / 1e9:.0f}s  {t[5]!r}")


def send(key):
    """Export every span and log record in memory. Raises SendError at the first batch Honeycomb does not accept."""
    hdr = {"x-honeycomb-team": key}
    te, le = OTLPSpanExporter(endpoint=env.otlp_url("traces"), headers=hdr), OTLPLogExporter(endpoint=env.otlp_url("logs"), headers=hdr)
    try:
        send_all([(te, SPANS.get_finished_spans()), (le, LOGS.get_finished_logs())])
    finally:
        te.shutdown(); le.shutdown()


def main(argv=None):
    env.load_env()
    ap = argparse.ArgumentParser(prog="python3 -m concierge")
    ap.add_argument("--start", required=True, help="UTC start, e.g. 2026-10-18T14:00Z")
    ap.add_argument("--hours", type=float, default=6)
    ap.add_argument("--per-day", type=float, default=150, help="conversations on an average weekday")
    ap.add_argument("--customers", type=int, default=300)
    ap.add_argument("--seed", type=int, help="random seed of the run (default: a fresh random one, printed and recorded in runs.log; pass it again to reproduce a run)")
    ap.add_argument("--customer-seed", type=int, help="seed for the customer pool (default: the run seed, so pass it to get the same people); keep it fixed to get the same people on every day")
    ap.add_argument("--story", action="store_true", help="apply the story beats in concierge/beats.py")
    ap.add_argument("--runaway", metavar="MIN-MAX", help="start MIN-MAX runaway valuation conversations per 24 h in this window (a trial outside the story dates; works with or without --story)")
    ap.add_argument("--env-name", help="optional: Honeycomb environment name; it must equal SIM_HONEYCOMB_ENV_NAME in .env, which names the environment "
                    "SIM_HONEYCOMB_API_KEY belongs to (a dry run uses it for the runs.log overlap check when .env has no name)")
    ap.add_argument("--max-age-days", type=int, default=guards.MAX_AGE_DAYS, help="refuse a window that starts longer ago than this (default %(default)s)")
    ap.add_argument("--dry-run", action="store_true", help="build and check everything, send nothing")
    a = ap.parse_args(argv)
    if a.customers > MAX_CUSTOMERS:
        raise SystemExit(f"--customers {a.customers} is more than the {MAX_CUSTOMERS} different customer names. Use {MAX_CUSTOMERS} or fewer.")
    runtime.RUN_ID = runlog.new_run_id()
    seed = a.seed if a.seed is not None else secrets.randbelow(10**9)
    start = parse_utc(a.start)
    endt = start + int(a.hours * 60 * MIN)
    guards.check_window(start, endt, a.max_age_days)
    key, env_name = guards.target("SIM_HONEYCOMB_API_KEY", a.env_name, send=not a.dry_run)
    if env_name == "trading-system-app":
        raise SystemExit("Never send simulated data to trading-system-app.")
    overlap = env_name and runlog.find_overlap(env_name, start, endt)
    if overlap and not a.dry_run:
        raise SystemExit(f"Window overlaps a run already in runs.log for env {env_name}: {overlap}")
    print(f"window {fmt_utc(start)} -> {fmt_utc(endt)}  run.id {runtime.RUN_ID}  seed {seed}")
    if overlap:
        print(f"WARNING: the window overlaps a run already in runs.log for env {env_name}: {overlap}. The real send will refuse it.")
    elif a.dry_run and not env_name:
        print("No overlap check: no environment name. Set SIM_HONEYCOMB_ENV_NAME in .env or pass --env-name.")
    beats.ACTIVE[:] = beats.STORY if a.story else []
    if a.runaway:
        beats.ACTIVE.append(beats.Beat("runaway valuation trial", start, endt, runaway=tuple(int(x) for x in a.runaway.split("-"))))
    convs = generate(start, endt, a.per_day, seed, a.customers, pool_seed=a.customer_seed)
    spans, logs = collect()
    errs = validate(spans, logs, start, endt)
    report(convs, spans, start, endt)
    report_runaway(convs)
    report_agent_bug(convs)
    if errs:
        print(f"\nVALIDATION FAILED ({len(errs)}):")
        for e in errs[:20]:
            print("  ", e)
        raise SystemExit(1)
    print("\nvalidation passed (rules R1-R9)")
    if a.dry_run:
        return len(convs), len(spans), len(LOGS.get_finished_logs()), sum("runaway" in c for c in convs)
    n_logs = len(LOGS.get_finished_logs())
    summary = (f"run_id={runtime.RUN_ID} env={env_name} conversations={len(convs)} spans={len(spans)} window={fmt_utc(start)}..{fmt_utc(endt)} "
               f"seed={seed} customer_seed={seed if a.customer_seed is None else a.customer_seed} customers={a.customers} per_day={a.per_day:g} "
               f"story={'yes' if a.story else 'no'} runaway={a.runaway or 'no'}")
    runlog.start_run("concierge-sim", summary)  # the window is blocked from here on, whatever happens to the send
    try:
        send(key)
    except SendError as e:
        runlog.settle_run("concierge-sim", summary, f"status={e.status} batches={e.accepted}/{e.total}")
        raise SystemExit(f"Honeycomb did not accept every batch ({e.accepted} of {e.total} went out). runs.log marks the window {e.status}, "
                         "so it stays blocked: check what is in Honeycomb before you send it again.")
    print(summary)
    runlog.settle_run("concierge-sim", summary)
    return len(convs), len(spans), n_logs, sum("runaway" in c for c in convs)
