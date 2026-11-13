package com.fakeco.securities.api

import org.junit.Assert.assertEquals
import org.junit.Test

class ModelsTest {
    @Test
    fun `message parses every card type and keeps unknown ones as Unknown`() {
        val json = """
            {"id": 7, "role": "assistant", "text": "Here you go", "outcome": "ok", "trace_id": "0af7651916cd43dd8448eb211c80319c",
             "feedback": null, "author": null, "created_at": "2026-11-13T03:00:00Z", "tool_calls": [],
             "cards": [
              {"type": "allocation", "items": [{"asset_class": "Stocks", "percent": 55, "value": 46316.35}]},
              {"type": "trades", "items": [{"id": "TRD-00001234", "side": "buy", "symbol": "NVD-EQ", "quantity": 10, "status": "pending"}]},
              {"type": "transfer_form"},
              {"type": "confirm", "kind": "transfer", "title": "Deposit ${'$'}250.00", "lines": ["From your bank account"]},
              {"type": "rebalance_plan", "moves": [{"asset_class": "Stocks", "from": 62, "to": 55}]},
              {"type": "ticket", "ticket_id": "TKT-7F3A9C21", "kind": "transfer", "state": "queued"},
              {"type": "chips", "options": ["Risk level: moderate"]},
              {"type": "valuations", "count": 12, "total": 84211.55},
              {"type": "sparkline", "points": [1, 2, 3]}
             ]}
        """.trimIndent()

        val m = ApiJson.decodeFromString<Message>(json)

        assertEquals(
            listOf(
                Card.Allocation(listOf(AllocationItem("Stocks", 55.0, 46316.35))),
                Card.Trades(listOf(Card.TradeItem("TRD-00001234", "buy", "NVD-EQ", 10.0, "pending"))),
                Card.TransferForm,
                Card.Confirm("transfer", "Deposit $250.00", listOf("From your bank account")),
                Card.RebalancePlan(listOf(Card.Move("Stocks", 62.0, 55.0))),
                Card.Ticket("TKT-7F3A9C21", "transfer", "queued"),
                Card.Chips(listOf("Risk level: moderate")),
                Card.Valuations(12, 84211.55),
                Card.Unknown("sparkline"),
            ),
            m.cards,
        )
        assertEquals("0af7651916cd43dd8448eb211c80319c", m.traceId)
    }

    @Test
    fun `person role and account id map from the spec names`() {
        val p = ApiJson.decodeFromString<Person>(
            """{"id": "CUS-0001", "role": "customer", "name": "Dana Ruiz", "email": "dana.ruiz@example.com", "note": "12 holdings", "account_id": "ACC-0001"}""",
        )
        assertEquals(Role.CUSTOMER, p.role)
        assertEquals("ACC-0001", p.accountId)
        assertEquals(Role.OPERATIONS, ApiJson.decodeFromString<Person>("""{"id": "OPS-kai", "role": "operations", "name": "Kai"}""").role)
    }
}
