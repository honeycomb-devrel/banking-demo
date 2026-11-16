package com.fakeco.securities.ui.customer

import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.api.Account
import com.fakeco.securities.api.AllocationItem
import com.fakeco.securities.api.ConversationSummary
import com.fakeco.securities.api.Notification
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Role
import com.fakeco.securities.api.Summary
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.Load
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.Instant

/** Screenshots of the customer dashboard (app/build/outputs/roborazzi/CustomerHome_*.png) and its buttons. */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class CustomerHomeTest {
    @get:Rule val compose = createComposeRule()

    @Test fun data() = shoot("data")

    @Test @Config(qualifiers = "+night")
    fun dataDark() = shoot("data_dark")

    /** The whole scrolling page on a tall screen, to see the lists below the fold. */
    @Test @Config(qualifiers = "w411dp-h1100dp-xxhdpi")
    fun dataFull() = shoot("data_full")

    @Test @Config(qualifiers = "w411dp-h1100dp-night-xxhdpi")
    fun dataFullDark() = shoot("data_full_dark")

    @Test fun loadError() = shoot("error", error = true)

    @Test @Config(qualifiers = "+night")
    fun loadErrorDark() = shoot("error_dark", error = true)

    @Test
    fun buttonsOpenTheChat() {
        val opened = mutableListOf<String?>()
        var switched = false
        compose.setContent {
            FakeCoTheme {
                CustomerHome(DANA, Load(SUMMARY, loading = false), Load(CONVERSATIONS, loading = false), Load(NOTES, loading = false),
                    onSwitchPerson = { switched = true }, onAskConcierge = { opened += null }, onOpenConversation = { opened += it })
            }
        }
        compose.onNodeWithText("Ask the Concierge").performClick()
        compose.onNodeWithText("Why was my transfer held?").performClick()
        compose.onNodeWithText("Switch person").performClick()
        assertEquals(listOf(null, "c-2"), opened)
        assertEquals(true, switched)
    }

    private fun shoot(name: String, error: Boolean = false) {
        val failed = "Could not reach the server."
        compose.setContent {
            FakeCoTheme {
                CustomerHome(
                    person = DANA,
                    summary = if (error) Load(error = failed, loading = false) else Load(SUMMARY, loading = false),
                    conversations = if (error) Load(error = failed, loading = false) else Load(CONVERSATIONS, loading = false),
                    // A reload that failed after a good one keeps the list and shows the error above it.
                    notifications = if (error) Load(NOTES, error = failed, loading = false) else Load(NOTES, loading = false),
                    onSwitchPerson = {},
                    onAskConcierge = {},
                    onOpenConversation = {},
                )
            }
        }
        compose.onRoot().captureRoboImage("build/outputs/roborazzi/CustomerHome_$name.png")
    }

    companion object {
        private fun ago(seconds: Long) = Instant.now().minusSeconds(seconds).toString()

        val DANA = Person("CUS-0001", Role.CUSTOMER, "Dana Ruiz", "dana@example.com", accountId = "ACC-0001")
        val SUMMARY = Summary(
            DANA,
            Account("ACC-0001", cashBalance = 8421.16, walletBalance = 1250.00, investedValue = 75790.39, totalValue = 85461.55),
            listOf(
                AllocationItem("Stocks", 55.0, 46316.35),
                AllocationItem("Bonds", 25.0, 21052.89),
                AllocationItem("Cash", 10.0, 8421.16),
                AllocationItem("Real Estate", 6.0, 5052.69),
                AllocationItem("Commodities", 4.0, 3368.46),
            ),
        )
        val CONVERSATIONS = listOf(
            ConversationSummary("c-1", "Show my portfolio", ago(30), 4),
            ConversationSummary("c-2", "Why was my transfer held?", ago(25 * 60), 1),
            ConversationSummary("c-3", "Rebalance to 60/40 stocks and bonds, and tell me what it costs in fees before you do it", ago(5 * 3600), 12),
        )
        val NOTES = listOf(
            Notification(3, "order.confirmed", "Your buy of 10 NVD-EQ was filled at $121.40.", ago(120)),
            Notification(2, "transfer.held", "Your withdrawal of $12,500.00 is being reviewed by our compliance team.", ago(3 * 3600)),
            Notification(1, "transfer.completed", "Your deposit of $250.00 arrived.", ago(20 * 3600)),
        )
    }
}
