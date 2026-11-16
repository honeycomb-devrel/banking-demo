package com.fakeco.securities.ui.chat

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalInspectionMode
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.api.AllocationItem
import com.fakeco.securities.api.Card
import com.fakeco.securities.api.ConversationSummary
import com.fakeco.securities.api.Message
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Role
import com.fakeco.securities.ui.FakeCoTheme
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.Instant

/** The chat screen in its main states, light and dark: ./gradlew recordRoborazziDebug writes build/outputs/roborazzi/Chat*.png. */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class ChatScreenshotTest {
    private val person = Person("CUS-0007", Role.CUSTOMER, "Priya Shah")
    private val now = 1_800_000_000_000L

    private fun capture(name: String, state: ChatUiState, nowMillis: Long = now) {
        for (dark in listOf(false, true)) {
            RuntimeEnvironment.setQualifiers(if (dark) "+night" else "+notnight")
            captureRoboImage("build/outputs/roborazzi/Chat_${name}_${if (dark) "dark" else "light"}.png") {
                CompositionLocalProvider(LocalInspectionMode provides true) {
                    FakeCoTheme { ChatScreen(state, person, nowMillis, ChatCallbacks()) }
                }
            }
        }
    }

    @Test
    fun newConversationWithStarterChips() = capture("empty", ChatUiState(conversations = emptyList()))

    /** Every card type, in two screenshots. Part 1: allocation, trades and the transfer form. */
    @Test
    @Config(qualifiers = "w411dp-h1500dp-xxhdpi")
    fun everyCardTypePart1() = capture("cards1", cards(everyCard.take(6)))

    /**
     * Part 2 (the end of the same conversation, scrolled to the bottom): an answered confirm card, a ticket,
     * an unknown card (draws nothing), a support message, valuations, chips, a rebalance plan and the live confirm card.
     */
    @Test
    @Config(qualifiers = "w411dp-h1900dp-xxhdpi")
    fun everyCardTypePart2() = capture("cards2", cards(everyCard))

    private fun cards(messages: List<Message>) = ChatUiState(
        conversationId = "c1",
        conversations = listOf(ConversationSummary("c1", "Show my portfolio", "", messages.size)),
        messages = messages,
        traceUrlTemplate = "https://ui.honeycomb.io/fakeco/environments/demo/trace?trace_id={trace_id}",
    )

    @Test
    fun waitingForTheAnswer() = capture(
        "waiting",
        ChatUiState(
            conversationId = "c1",
            messages = listOf(user(1, "Show my portfolio"), assistant(2, "Here is how your portfolio is split up.", Card.Allocation(allocation))),
            pendingUser = PendingUser("What is each of my investments worth right now?", chip = true),
            phase = Phase.Waiting(now - 12_000),
        ),
    )

    @Test
    fun thinking() = capture(
        "thinking",
        ChatUiState(pendingUser = PendingUser("Show my portfolio", chip = true), phase = Phase.Waiting(now - 2_000)),
    )

    @Test
    fun theConciergeCouldNotAnswer() = capture(
        "error",
        ChatUiState(
            conversationId = "c1",
            conversations = listOf(ConversationSummary("c1", "Show my pending trades", "", 2)),
            messages = listOf(user(1, "Show my pending trades"), assistant(2, "You have one pending trade.", Card.Trades(listOf(trade)))),
            pendingUser = PendingUser("Change trade TRD-00004821 to 20 shares", chip = false),
            phase = Phase.Failed("502 Bad Gateway"),
        ),
    )

    @Test
    fun conversationList() = capture(
        "list",
        ChatUiState(
            showingList = true,
            conversationId = "c2",
            conversations = listOf(
                ConversationSummary("c1", "Rebalance my portfolio", Instant.now().minusSeconds(300).toString(), 8),
                ConversationSummary("c2", "Transfer money", Instant.now().minusSeconds(7200).toString(), 4),
                ConversationSummary("c3", "Show my pending trades", "2026-11-02T16:05:00Z", 2),
            ),
        ),
    )

    private companion object {
        fun user(id: Long, text: String) = Message(id, "user", text)
        fun assistant(id: Long, text: String, vararg cards: Card, feedback: String? = null) =
            Message(id, "assistant", text, cards.toList(), outcome = "ok", traceId = "0af7651916cd43dd8448eb211c80319c", feedback = feedback)

        val allocation = listOf(
            AllocationItem("Stocks", 55.0, 46316.35),
            AllocationItem("Bonds", 25.0, 21052.89),
            AllocationItem("Cash", 10.0, 8421.16),
            AllocationItem("Real Estate", 6.0, 5052.69),
            AllocationItem("Commodities", 4.0, 3368.46),
        )
        val trade = Card.TradeItem("TRD-00004821", "buy", "NVD-EQ", 10.0, "pending")

        val everyCard = listOf(
            user(1, "Show my portfolio"),
            assistant(2, "Here is how your portfolio is split up:\n- Stocks are 55 %\n- Bonds are 25 %", Card.Allocation(allocation), feedback = "up"),
            user(3, "Show my pending trades"),
            assistant(4, "You have two pending trades.", Card.Trades(listOf(trade, Card.TradeItem("TRD-00004822", "sell", "GLD-CM", 3.5, "partially_filled")))),
            user(5, "Transfer money"),
            assistant(6, "How much would you like to move?", Card.TransferForm),
            user(7, "Add $250.00 to my account."),
            assistant(8, "Please confirm the deposit.", Card.Confirm("transfer", "Deposit $250.00", listOf("From your bank account", "Arrives in 1 to 2 business days")), feedback = "down"),
            user(9, "Confirm"),
            assistant(10, "Done. Your deposit is queued.", Card.Ticket("TKT-7F3A9C21", "transfer", "queued"), Card.Unknown("future_card")),
            Message(11, "support", "Hi Priya, I checked your deposit; it arrives tomorrow.", author = "SUP-ava"),
            user(12, "What is each of my investments worth right now?"),
            assistant(13, "I valued every holding.", Card.Valuations(12, 84211.55), Card.Chips(listOf("Show my portfolio", "Rebalance my portfolio"))),
            user(14, "Risk level: moderate"),
            assistant(
                15,
                "Here is the plan for a moderate risk level.",
                Card.RebalancePlan(listOf(Card.Move("Stocks", 62.0, 55.0), Card.Move("Bonds", 18.0, 25.0), Card.Move("Cash", 10.0, 10.0))),
                Card.Confirm("rebalance", "Rebalance to moderate", listOf("3 asset classes change")),
            ),
        )
    }
}
