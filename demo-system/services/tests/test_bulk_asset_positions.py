"""The flag bulk_asset_positions: a whale's valuation with the bulk tool costs far fewer tokens than with the per-asset tool, and a change of the flag
makes a "deploy" marker that names nothing. No database, no network, no waits."""
import asyncio, re

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from fakeco import api, config, faults, honeycomb, telemetry
from fakeco.agents import loop, tools
from fakeco.agents.loop import ToolResult
from fakeco.model import jd

ASSETS = [{"asset_id": f"AST-{i:06d}", "symbol": f"SYM{i}", "name": f"Symbol {i} Holdings"} for i in range(120)]
QUESTION = "Value every asset in account ACC-0058, one asset at a time, and report each valuation."


async def fake_backend(name, args):
    """What portfolio-service answers: the shapes of backends/portfolio.py."""
    if name == "list_assets":
        r = {"account_id": args["account_id"], "assets": ASSETS}
    elif name == "get_asset_valuation":
        a = next(a for a in ASSETS if a["asset_id"] == args["asset_id"])
        r = {**a, "quantity": 10, "price": 5.0, "market_value": 50.0, "as_of": "2026-11-19", "closes": [{"date": f"2025-{d:05d}", "close": 5.0 + d / 1000} for d in range(300)]}
    elif name == "get_asset_positions":
        r = [{"asset": s, "position": 50.0} for s in args["assets"]]
    else:
        raise KeyError(name)
    return ToolResult(jd(r), data=r)


def whale_turn(monkeypatch, bulk):
    """(answer, input tokens of every model call, tool names called) of a valuation run over 120 assets."""
    spans, tp = InMemorySpanExporter(), TracerProvider()
    tp.add_span_processor(SimpleSpanProcessor(spans))
    monkeypatch.setattr(telemetry, "tracer", lambda: tp.get_tracer("test"))
    monkeypatch.setenv("FAKECO_MODEL_SPEED", "0")
    monkeypatch.setattr(tools, "backend", fake_backend)

    async def no_faults(name):
        return None
    monkeypatch.setattr(faults, "get", no_faults)
    res = asyncio.run(loop.run(tools.specialist("portfolio-specialist", bulk=bulk), [{"role": "user", "content": QUESTION}], {}))
    chats = [s for s in spans.get_finished_spans() if s.name.startswith("chat ")]
    return res, [s.attributes["gen_ai.usage.input_tokens"] for s in chats]


def test_bulk_tool_values_a_whale_in_a_few_tokens(monkeypatch):
    slow, slow_tokens = whale_turn(monkeypatch, bulk=False)
    fast, fast_tokens = whale_turn(monkeypatch, bulk=True)
    # without the flag the history grows by every valuation until the model rejects it; with it one bulk call replaces every per-asset check
    assert slow.outcome == "context_overflow" and max(slow_tokens) > config.CONTEXT_LIMIT_TOKENS
    assert set(slow.used) == {"list_assets", "get_asset_valuation"}
    assert fast.used == ["list_assets", "get_asset_positions"] and fast.outcome == "ok"
    assert fast.answer == "All 120 assets are valued. Together they are worth $6,000.00."
    assert max(fast_tokens) < max(slow_tokens) / 20


def test_bulk_tool_request_and_result_hold_nothing_extra(monkeypatch):
    res, _ = whale_turn(monkeypatch, bulk=True)
    bulk = next(c for c in res.calls if c["tool"] == "get_asset_positions")
    assert bulk["arguments"]["assets"] == [a["symbol"] for a in ASSETS]
    assert set(re.findall(r'"(\w+)":', bulk["result"])) == {"asset", "position"}


@pytest.mark.parametrize("flag,title", [("bulk_asset_positions", r"deploy [0-9a-f]{7}"), ("venue_slow", "configuration change")])
def test_flag_changes_make_markers_that_name_nothing(monkeypatch, flag, title):
    made = []

    async def marker(message, kind, start, end=None):
        made.append((message, kind))
    monkeypatch.setattr(honeycomb, "marker", marker)
    for _ in range(2):   # on, then off
        asyncio.run(api.change_marker(flag, 0))
    assert len(made) == 2 and all(re.fullmatch(title, m) for m, _ in made)
    assert {k for _, k in made} == {"deploy" if flag == "bulk_asset_positions" else "config"}
    if flag == "bulk_asset_positions":
        assert made[0][0] != made[1][0]   # each release has its own build id
