"""Command line for the Concierge simulator: build, check, report, and optionally send."""
import argparse, os, secrets, time
from collections import Counter
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

from common import env, runlog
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
    """Export every span and log record in memory. Exits without returning when Honeycomb does not accept them."""
    hdr = {"x-honeycomb-team": key}
    te, le = OTLPSpanExporter(endpoint=env.otlp_url("traces"), headers=hdr), OTLPLogExporter(endpoint=env.otlp_url("logs"), headers=hdr)
    sp, lg = SPANS.get_finished_spans(), LOGS.get_finished_logs()
    results = [te.export(sp[i:i + 500]) for i in range(0, len(sp), 500)] + [le.export(lg[i:i + 500]) for i in range(0, len(lg), 500)]
    te.shutdown(); le.shutdown()
    if any(r.name != "SUCCESS" for r in results):
        raise SystemExit("Honeycomb did not accept every batch. Nothing was written to runs.log; check the key and endpoint.")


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
    ap.add_argument("--env-name", help="Honeycomb environment name that SIM_HONEYCOMB_API_KEY belongs to (recorded in runs.log)")
    ap.add_argument("--dry-run", action="store_true", help="build and check everything, send nothing")
    a = ap.parse_args(argv)
    if a.customers > MAX_CUSTOMERS:
        raise SystemExit(f"--customers {a.customers} is more than the {MAX_CUSTOMERS} different customer names. Use {MAX_CUSTOMERS} or fewer.")
    runtime.RUN_ID = runlog.new_run_id()
    seed = a.seed if a.seed is not None else secrets.randbelow(10**9)
    start = parse_utc(a.start)
    endt = start + int(a.hours * 60 * MIN)
    if endt > time.time_ns() - 60 * MIN:
        raise SystemExit(f"End {fmt_utc(endt)} is less than 1 h before now. Pick an earlier start.")
    if not a.dry_run:
        key = os.environ.get("SIM_HONEYCOMB_API_KEY")
        if not (a.env_name and key):
            raise SystemExit("Sending needs --env-name and SIM_HONEYCOMB_API_KEY in .env (or use --dry-run).")
        if a.env_name == "trading-system-app":
            raise SystemExit("Never send simulated data to trading-system-app.")
        w = runlog.find_overlap(a.env_name, start, endt)
        if w:
            raise SystemExit(f"Window overlaps a run already in runs.log for env {a.env_name}: {w}")
    print(f"window {fmt_utc(start)} -> {fmt_utc(endt)}  run.id {runtime.RUN_ID}  seed {seed}")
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
    send(key)
    summary = f"run_id={runtime.RUN_ID} env={a.env_name} conversations={len(convs)} spans={len(spans)} window={fmt_utc(start)}..{fmt_utc(endt)} seed={seed}"
    print(summary)
    runlog.log_run("concierge-sim", summary)
    return len(convs), len(spans), n_logs, sum("runaway" in c for c in convs)
