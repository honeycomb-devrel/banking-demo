// Types of the public API, section 3 of demo-system/SPEC.md. Field names are the JSON names.
// Unknown JSON fields are ignored (see Json in ApiClient.kt), so the server can add fields.
package com.fakeco.securities.api

import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonContentPolymorphicSerializer
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

@Serializable
enum class Role(val json: String) {
    @SerialName("customer") CUSTOMER("customer"),
    @SerialName("support") SUPPORT("support"),
    @SerialName("operations") OPERATIONS("operations"),
    @SerialName("compliance") COMPLIANCE("compliance"),
}

// 3.1 Session

@Serializable
data class Person(
    val id: String,
    val role: Role,
    val name: String,
    val email: String = "",
    val note: String = "",
    @SerialName("account_id") val accountId: String? = null,
)

@Serializable
data class Personas(val customers: List<Person>, val staff: List<Person>)

@Serializable
data class LoginResponse(val token: String, val user: Person)

@Serializable
data class AppConfig(
    @SerialName("service_name") val serviceName: String = "",
    val version: String = "",
    @SerialName("otlp_path") val otlpPath: String = "",
    val environment: String = "",
    /** Null, or a URL template with {trace_id}: show a "View trace" link next to assistant messages. */
    @SerialName("honeycomb_trace_url") val honeycombTraceUrl: String? = null,
)

// 3.2 Customer

@Serializable
data class Account(
    val id: String,
    @SerialName("cash_balance") val cashBalance: Double,
    @SerialName("wallet_balance") val walletBalance: Double,
    @SerialName("invested_value") val investedValue: Double,
    @SerialName("total_value") val totalValue: Double,
)

@Serializable
data class AllocationItem(
    @SerialName("asset_class") val assetClass: String,
    val percent: Double,
    val value: Double,
)

@Serializable
data class Summary(val customer: Person, val account: Account, val allocation: List<AllocationItem>)

@Serializable
data class Trade(
    val id: String,
    val side: String,
    val symbol: String,
    val quantity: Double,
    @SerialName("order_type") val orderType: String = "market",
    val status: String,
    @SerialName("filled_quantity") val filledQuantity: Double = 0.0,
    @SerialName("avg_price") val avgPrice: Double? = null,
    @SerialName("ticket_id") val ticketId: String? = null,
    @SerialName("reject_reason") val rejectReason: String? = null,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
)

@Serializable
data class Transfer(
    val id: String,
    val direction: String,
    val amount: Double,
    val counterparty: String,
    val status: String,
    @SerialName("ticket_id") val ticketId: String? = null,
    val reason: String? = null,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
)

@Serializable
data class Notification(val id: Long, val kind: String, val text: String, @SerialName("created_at") val createdAt: String)

// 3.3 Chat

@Serializable
data class ConversationSummary(
    val id: String,
    val title: String,
    @SerialName("updated_at") val updatedAt: String,
    @SerialName("message_count") val messageCount: Int,
)

@Serializable
data class Conversation(
    val id: String,
    @SerialName("customer_id") val customerId: String,
    val messages: List<Message>,
)

@Serializable
data class Message(
    val id: Long,
    /** "user", "assistant" or "support". */
    val role: String,
    val text: String = "",
    val cards: List<Card> = emptyList(),
    /** "ok", "tool_timeout_recovered", "context_overflow", "agent_bug", "error" or null. */
    val outcome: String? = null,
    @SerialName("trace_id") val traceId: String? = null,
    /** "up", "down" or null. */
    val feedback: String? = null,
    val author: String? = null,
    @SerialName("created_at") val createdAt: String = "",
)

@Serializable
data class ChatRequest(
    @SerialName("conversation_id") val conversationId: String?,
    val message: String,
    /** True when the text came from a button (chip, card), false when typed. */
    val chip: Boolean,
)

@Serializable
data class ChatResponse(@SerialName("conversation_id") val conversationId: String, val message: Message)

@Serializable
data class FeedbackRequest(val rating: String)

@Serializable
data class OkResponse(val ok: Boolean = true)

/** Chat cards (SPEC 3.3). Unknown card types parse as [Card.Unknown] and are not drawn. */
@Serializable(with = CardSerializer::class)
sealed interface Card {
    @Serializable
    @SerialName("allocation")
    data class Allocation(val items: List<AllocationItem>) : Card

    @Serializable
    data class TradeItem(val id: String, val side: String, val symbol: String, val quantity: Double, val status: String)

    @Serializable
    @SerialName("trades")
    data class Trades(val items: List<TradeItem>) : Card

    @Serializable
    @SerialName("transfer_form")
    data object TransferForm : Card

    @Serializable
    @SerialName("confirm")
    data class Confirm(val kind: String, val title: String, val lines: List<String> = emptyList()) : Card

    @Serializable
    data class Move(@SerialName("asset_class") val assetClass: String, val from: Double, val to: Double)

    @Serializable
    @SerialName("rebalance_plan")
    data class RebalancePlan(val moves: List<Move>) : Card

    @Serializable
    @SerialName("ticket")
    data class Ticket(@SerialName("ticket_id") val ticketId: String, val kind: String, val state: String) : Card

    @Serializable
    @SerialName("chips")
    data class Chips(val options: List<String>) : Card

    @Serializable
    @SerialName("valuations")
    data class Valuations(val count: Int, val total: Double) : Card

    @Serializable
    data class Unknown(val type: String = "") : Card
}

object CardSerializer : JsonContentPolymorphicSerializer<Card>(Card::class) {
    override fun selectDeserializer(element: JsonElement): KSerializer<out Card> =
        when (element.jsonObject["type"]?.jsonPrimitive?.content) {
            "allocation" -> Card.Allocation.serializer()
            "trades" -> Card.Trades.serializer()
            "transfer_form" -> Card.TransferForm.serializer()
            "confirm" -> Card.Confirm.serializer()
            "rebalance_plan" -> Card.RebalancePlan.serializer()
            "ticket" -> Card.Ticket.serializer()
            "chips" -> Card.Chips.serializer()
            "valuations" -> Card.Valuations.serializer()
            else -> Card.Unknown.serializer()
        }
}

// 3.4 Support

@Serializable
data class ConversationRow(
    val id: String,
    @SerialName("customer_id") val customerId: String,
    @SerialName("customer_name") val customerName: String,
    val title: String,
    @SerialName("last_outcome") val lastOutcome: String? = null,
    @SerialName("has_negative_feedback") val hasNegativeFeedback: Boolean = false,
    @SerialName("message_count") val messageCount: Int = 0,
    @SerialName("updated_at") val updatedAt: String = "",
)

// 3.5 Operations

@Serializable
data class Service(val name: String, val kind: String, val healthy: Boolean, @SerialName("latency_ms") val latencyMs: Double)

@Serializable
data class Queue(
    val queue: String,
    val ready: Int,
    val inflight: Int,
    val retry: Int,
    val dlq: Int,
    @SerialName("oldest_ready_age_s") val oldestReadyAgeS: Double = 0.0,
    val consumer: String = "",
    @SerialName("processed_5m") val processed5m: Int = 0,
    @SerialName("failed_5m") val failed5m: Int = 0,
)

// 3.6 Compliance

@Serializable
data class Hold(
    val transfer: Transfer,
    val customer: Person,
    @SerialName("ticket_id") val ticketId: String,
    @SerialName("risk_score") val riskScore: Double,
    @SerialName("hold_reason") val holdReason: String,
)

@Serializable
data class ErrorBody(val error: ErrorDetail? = null)

@Serializable
data class ErrorDetail(val code: String = "error", val message: String = "")
