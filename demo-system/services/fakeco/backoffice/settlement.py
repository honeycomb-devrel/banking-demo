"""settlement-service: stores settlement instructions as orders fill, and settles the pending ones in a run."""
import asyncio, random

from opentelemetry.trace import SpanKind
from pydantic import BaseModel

from .. import db, faults, queue, telemetry
from ..app import create_app
from ._common import around, outside, start_run

CHUNK = 10


class Run(BaseModel):
    run_id: int


async def handle(m, span):
    p = m["payload"]
    span.set_attributes({"order.id": p["trade_id"], "order.symbol": p["symbol"], "order.notional_usd": p["notional"]})
    if await db.fetchval("SELECT 1 FROM settlement_instructions WHERE trade_id = %s", p["trade_id"]):   # delivered twice
        span.set_attribute("queue.duplicate", True)
        return "completed"
    await db.execute("INSERT INTO settlement_instructions (trade_id, symbol, notional) VALUES (%s, %s, %s)", p["trade_id"], p["symbol"], p["notional"])
    return "completed"


async def settle_chunk(rows, i, n, fail_rate):
    """Deliver one chunk of instructions to the clearing agency's custody account. A failed delivery is bought in on the market."""
    failed = False
    with telemetry.tracer().start_as_current_span("settle.chunk", attributes={"chunk.index": i, "chunk.of": n, "settlement.instructions": len(rows)}) as sp:
        await asyncio.sleep(around(.03))
        if fail_rate and random.random() < fail_rate:
            failed = True
            with telemetry.tracer().start_as_current_span("delivery.failed", attributes={"settlement.fail_reason": "counterparty_short"}) as d:
                await asyncio.sleep(around(.04))
                telemetry.fail(d, "SettlementFail", "failed delivery: counterparty short")
            with telemetry.tracer().start_as_current_span("buy_in", attributes={"settlement.buy_in": True}):
                await asyncio.sleep(around(.3))
            sp.set_attribute("settlement.failed", True)
        await db.execute("UPDATE settlement_instructions SET status = %s WHERE id = ANY(%s)", "bought_in" if failed else "settled", [r["id"] for r in rows])
    return failed


async def settlement(sp, run_id):
    """Settle the pending instructions in chunks of CHUNK: net per security, submit the file to the clearing agency, then book each chunk."""
    rows = await db.fetch("UPDATE settlement_instructions SET status = 'in_run', run_id = %s WHERE status = 'pending' RETURNING id, symbol, notional", run_id)
    sp.set_attributes({"messaging.system": "postgresql", "messaging.destination.name": "settlement.instructions", "messaging.operation.type": "process",
                       "messaging.consumer.group.name": "settlement-service-workers", "messaging.batch.message_count": len(rows)})
    net = {}
    for r in rows:
        net[r["symbol"]] = net.get(r["symbol"], 0) + r["notional"]
    for sym, notional in sorted(net.items()):
        with telemetry.tracer().start_as_current_span("net_position", attributes={"settlement.symbol": sym, "settlement.net_notional_usd": round(notional, 2)}):
            pass
    if rows:
        await outside("clearing.submit_file", "clearing-gateway", around(.4), **{"clearing.file_records": len(rows)})
    chunks = [rows[i:i + CHUNK] for i in range(0, len(rows), CHUNK)]
    p = await faults.get("settle_fail")
    rate = float(p.get("rate", .25)) if p is not None else 0.0
    fails = 0
    for i, chunk in enumerate(chunks):
        fails += await settle_chunk(chunk, i, len(chunks), rate)
    sp.set_attributes({"settlement.chunks": len(chunks), "settlement.failed_deliveries": fails, "queue.outcome": "completed"})
    return f"{len(rows)} instructions, {fails} fails"


def build():
    app = create_app(workers=[lambda: queue.worker("settlement.instructions", handle)])

    @app.post("/v1/runs")
    async def runs(b: Run):
        return start_run(b.run_id, "process settlement.instructions", lambda sp: settlement(sp, b.run_id), kind=SpanKind.CONSUMER)

    return app
