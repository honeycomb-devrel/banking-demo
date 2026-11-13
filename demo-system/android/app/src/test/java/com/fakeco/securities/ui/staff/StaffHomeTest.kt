package com.fakeco.securities.ui.staff

import androidx.compose.runtime.Composable
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.api.ConversationRow
import com.fakeco.securities.api.Hold
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Queue
import com.fakeco.securities.api.Role
import com.fakeco.securities.api.Service
import com.fakeco.securities.api.Transfer
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.Load
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.Instant

/** Screenshots of each staff home (app/build/outputs/roborazzi/StaffHome_*.png), light and dark. */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class StaffHomeTest {
    @get:Rule val compose = createComposeRule()

    @Test fun support() = shoot("support", AVA) { SupportHome(Load(CONVERSATIONS, loading = false)) }

    @Test @Config(qualifiers = "+night")
    fun supportDark() = shoot("support_dark", AVA) { SupportHome(Load(CONVERSATIONS, loading = false)) }

    @Test @Config(qualifiers = "w411dp-h1400dp-xxhdpi")
    fun operations() = shoot("operations", KAI) { OperationsHome(Load(SERVICES, loading = false), Load(QUEUES, loading = false)) }

    @Test @Config(qualifiers = "w411dp-h1400dp-night-xxhdpi")
    fun operationsDark() = shoot("operations_dark", KAI) { OperationsHome(Load(SERVICES, loading = false), Load(QUEUES, loading = false)) }

    @Test fun compliance() = shoot("compliance", MIRA) { ComplianceHome(Load(HOLDS, loading = false)) }

    @Test @Config(qualifiers = "+night")
    fun complianceDark() = shoot("compliance_dark", MIRA) { ComplianceHome(Load(HOLDS, loading = false)) }

    /** Services failed on the first load (error, no data); queues are still loading. */
    @Test fun loadError() = shoot("error", KAI) { OperationsHome(Load(error = FAILED, loading = false), Load()) }

    @Test @Config(qualifiers = "+night")
    fun loadErrorDark() = shoot("error_dark", KAI) { OperationsHome(Load(error = FAILED, loading = false), Load()) }

    private fun shoot(name: String, person: Person, body: @Composable () -> Unit) {
        compose.mainClock.autoAdvance = false // keeps the loading spinner still
        compose.setContent { FakeCoTheme { StaffHome(person, onSwitchPerson = {}) { body() } } }
        compose.mainClock.advanceTimeBy(500)
        compose.onRoot().captureRoboImage("build/outputs/roborazzi/StaffHome_$name.png")
    }

    companion object {
        private const val FAILED = "500 Internal Server Error"

        private fun ago(seconds: Long) = Instant.now().minusSeconds(seconds).toString()

        val AVA = Person("SUP-ava", Role.SUPPORT, "Ava Chen")
        val KAI = Person("OPS-kai", Role.OPERATIONS, "Kai Morgan")
        val MIRA = Person("CMP-mira", Role.COMPLIANCE, "Mira Patel")

        val CONVERSATIONS = listOf(
            ConversationRow("c-9", "CUS-0007", "Sam Okafor", "Where is my withdrawal?", "tool_timeout_recovered", true, 6, ago(40)),
            ConversationRow("c-8", "CUS-0001", "Dana Ruiz", "Show my portfolio", "ok", false, 4, ago(9 * 60)),
            ConversationRow("c-7", "CUS-0012", "Lee Novak", "Rebalance to 60/40 and explain every trade it will place on my account", "agent_bug", false, 8, ago(2 * 3600)),
            ConversationRow("c-6", "CUS-0003", "Priya Shah", "Did my trade go through?", "context_overflow", true, 11, ago(4 * 3600)),
            ConversationRow("c-5", "CUS-0021", "Jo Alvarez", "New conversation", null, false, 1, ago(6 * 3600)),
        )

        val SERVICES = listOf(
            Service("portfolio-service", "backend", true, 4.0),
            Service("venue-gateway", "backoffice", false, 0.0),
            Service("concierge-api", "edge", true, 12.0),
            Service("PortfolioSpecialist", "agent", true, 230.0),
            Service("ledger-service", "backoffice", true, 7.0),
            Service("notification-service", "backoffice", true, 3.0),
        )

        val QUEUES = listOf(
            Queue("orders", 3, 1, 0, 2, 14.2, "order-router", 40, 1),
            Queue("transfers.outbound", 0, 0, 1, 0, 0.0, "ach-gateway", 12, 0),
            Queue("sweeps", 41, 4, 0, 0, 95.0, "sweep-service", 120, 0),
            Queue("notifications", 1250, 8, 3, 17, 300.0, "notification-service", 3200, 17),
        )

        val HOLDS = listOf(
            Hold(
                Transfer("TRF-00000412", "out", 12500.0, "bank", "held", "TKT-7F3A9C21", createdAt = ago(20 * 60)),
                Person("CUS-0007", Role.CUSTOMER, "Sam Okafor"),
                "TKT-7F3A9C21", 0.83, "amount over $10,000",
            ),
            Hold(
                Transfer("TRF-00000409", "in", 4800.0, "card", "held", "TKT-1B2C3D4E", createdAt = ago(3 * 3600)),
                Person("CUS-0012", Role.CUSTOMER, "Lee Novak"),
                "TKT-1B2C3D4E", 0.52, "new counterparty and three deposits in an hour",
            ),
            Hold(
                Transfer("TRF-00000401", "out", 950.0, "bank", "held", "TKT-99AA00BB", createdAt = ago(5 * 3600)),
                Person("CUS-0003", Role.CUSTOMER, "Priya Shah"),
                "TKT-99AA00BB", 0.21, "first withdrawal after a password reset",
            ),
        )
    }
}
