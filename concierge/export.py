"""Export a built run as OTLP JSONL that the takeout-telemetry replayer can send again and again (`python3 -m concierge --export DIR`).

The directory holds `traces.jsonl`, `logs.jsonl`, `shapes.yaml` and `rewrite-manifest.yaml` (the format contract is in the README, "Export for takeout-telemetry").
Nothing here sends anything. One line is one OTLP/HTTP JSON request body; the lines of a file are in time order of their earliest event, and a
trace stays in one line unless it is too big for one (then it takes a few neighbouring lines).
"""
import base64, json, os, re
from google.protobuf.json_format import MessageToDict
from opentelemetry.exporter.otlp.proto.common._log_encoder import encode_logs
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans

from common.timeutil import fmt_utc

MAX_LINE_BYTES = 1 << 20   # no line is longer than this (1 MiB; Honeycomb takes 15 MB). A line that would be longer is cut in halves.
LINE_ITEMS = 200           # traces are put together in one line while the line holds at most this many spans (log records)
LINE_SPREAD_NS = 10 * 10**9  # ... and their first events are at most this far apart: the replayer sends a line at its earliest event, so a line must not reach far ahead
FILES = {"traces": "traces.jsonl", "logs": "logs.jsonl"}
# The replayer rewrites traceId, session.id and gen_ai.conversation.id itself, but not build.id. This manifest, beside the data files, gives build.id a new
# value in every order (every request id): the readable "build-<start>-" stays and the last segment changes. (One mapping per order, not per pass.)
REWRITE_MANIFEST = """rewrite-manifest:
  version: 1
  scope: per-request
  applies-to:
  - traces.jsonl
  - logs.jsonl
  rewrite:
  - attribute: build.id
    strategy: preserve-prefix
    separator: '-'
    keep-segments: -1
    suffix: hex
    suffix-length: 6
  never-rewrite:
  - service.name
"""
_TIME = re.compile(r'"(?:startTimeUnixNano|endTimeUnixNano|timeUnixNano|observedTimeUnixNano)":\s*"(\d+)"')   # what the takeout packer reads as event times


def _hex(b64): return base64.b64decode(b64).hex()


def _body(signal, items):
    """One request body (a JSON line) for `items`: hex ids, nanosecond timestamps as strings (protobuf JSON gives both)."""
    top, inner, rows = ("resourceSpans", "scopeSpans", "spans") if signal == "traces" else ("resourceLogs", "scopeLogs", "logRecords")
    d = MessageToDict(encode_spans(items) if signal == "traces" else encode_logs(items), use_integers_for_enums=True)
    for res in d[top]:
        for scope in res[inner]:
            for row in scope[rows]:
                for k in ("traceId", "spanId", "parentSpanId"):
                    if k in row:
                        row[k] = _hex(row[k])
                for link in row.get("links", []):
                    link["traceId"], link["spanId"] = _hex(link["traceId"]), _hex(link["spanId"])
    return json.dumps(d, separators=(",", ":"))   # ASCII only, so a line's length in bytes is its length in characters (`wc -L`)


def _fit(signal, items):
    body = _body(signal, items)
    if len(body) <= MAX_LINE_BYTES or len(items) == 1:
        yield body
    else:
        half = len(items) // 2
        yield from _fit(signal, items[:half])
        yield from _fit(signal, items[half:])


def _lines(signal, items):
    """The lines (JSON text) for all `items`: grouped by trace, groups in time order, neighbouring groups put together (LINE_ITEMS, LINE_SPREAD_NS)."""
    when = (lambda s: s.start_time) if signal == "traces" else (lambda r: r.log_record.timestamp)
    tid = (lambda s: s.context.trace_id) if signal == "traces" else (lambda r: r.log_record.trace_id)
    groups = {}
    for i, it in enumerate(items):
        groups.setdefault(tid(it) or ("none", i), []).append(it)   # a log record without a trace is a group of its own
    ordered = sorted((sorted(g, key=when) for g in groups.values()), key=lambda g: when(g[0]))
    line, first = [], 0
    for g in ordered:
        if line and (len(line) + len(g) > LINE_ITEMS or when(g[0]) - first > LINE_SPREAD_NS):
            yield from _fit(signal, line)
            line = []
        if not line:
            first = when(g[0])
        line += g
    if line:
        yield from _fit(signal, line)


def _yaml(v): return json.dumps(v)   # JSON is YAML: quoted strings, numbers, lists and maps


def shapes_yaml(meta, counts, services, earliest, latest):
    """shapes.yaml with the computed fields of the files (the way takeout's `packer` computes them), the descriptor prose and the provenance."""
    return "\n".join([
        "replay-shape:",
        f"    name: {meta['name']}",
        f"    title: {_yaml(meta['title'])}",
        f"    source-environment: {_yaml(meta['source'])}",
        "    available: true",
        f"    purpose: {_yaml(meta['purpose'])}",
        f"    description: {_yaml(meta['description'])}",
        "    signals:", "        - traces", "        - logs",
        "    format: otlp-protobuf-json",
        f'    start-time: "{fmt_utc(earliest)}"',
        f'    end-time: "{fmt_utc(latest)}"',
        f"    duration: {max(1, round((latest - earliest) / 60e9))}m",
        f"    total-events: {counts['traces'] + counts['logs']}",
        "    event-breakdown:",
        f"        trace-spans: {counts['traces']}",
        f"        log-records: {counts['logs']}",
        "        metric-datapoints: 0",
        "    services:", *[f"        - {s}" for s in sorted(services)],
        "    files:", "        - name: traces.jsonl", "          signal: traces", "        - name: logs.jsonl", "          signal: logs",
        "    provenance:", *[f"        {k}: {_yaml(v)}" for k, v in meta["provenance"].items()],
    ]) + "\n"


def write(out_dir, spans, logs, meta, dry_run=False):
    """Write the three files into `out_dir` (nothing, for a dry run) and return the summary. `spans` and `logs` are what the exporters hold; `meta` has the
    descriptor prose and provenance (see cli.py). The files appear together at the end; a failure while writing leaves no file under its final name."""
    out_dir = os.fspath(out_dir)
    counts, longest, size, services, times = {}, {}, {}, set(), []
    tmp = {s: os.path.join(out_dir, FILES[s] + ".tmp") for s in FILES}
    if not dry_run:
        os.makedirs(out_dir, exist_ok=True)
    for signal, items in (("traces", spans), ("logs", logs)):
        counts[signal], longest[signal], size[signal] = len(items), 0, 0
        services |= {i.resource.attributes["service.name"] for i in items}
        f = None if dry_run else open(tmp[signal], "w")
        for body in _lines(signal, items):
            ts = [int(x) for x in _TIME.findall(body) if int(x) > 0]
            times += [min(ts), max(ts)]
            longest[signal], size[signal] = max(longest[signal], len(body)), size[signal] + len(body) + 1
            if f:
                f.write(body + "\n")
        if f:
            f.close()
    earliest, latest = min(times), max(times)
    text = shapes_yaml(meta, counts, services, earliest, latest)
    if not dry_run:
        for name, content in (("shapes.yaml", text), ("rewrite-manifest.yaml", REWRITE_MANIFEST)):
            with open(os.path.join(out_dir, name + ".tmp"), "w") as f:
                f.write(content)
        for name in [*FILES.values(), "rewrite-manifest.yaml", "shapes.yaml"]:
            os.replace(os.path.join(out_dir, name + ".tmp"), os.path.join(out_dir, name))
    return {"counts": counts, "longest": longest, "bytes": size, "start": earliest, "end": latest, "services": len(services)}
