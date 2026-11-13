// Read-only staff home screens, drawn from the web pages support/Conversations.tsx,
// ops/Overview.tsx and compliance/Holds.tsx. Stateless: StaffHomeFragment loads the data and
// passes it in, so screenshot tests render them directly.
package com.fakeco.securities.ui.staff

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.ui.unit.dp
import com.fakeco.securities.api.ConversationRow
import com.fakeco.securities.api.Hold
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Queue
import com.fakeco.securities.api.Role
import com.fakeco.securities.api.Service
import com.fakeco.securities.ui.AppTopBar
import com.fakeco.securities.ui.ErrorBox
import com.fakeco.securities.ui.Load
import com.fakeco.securities.ui.Loading
import com.fakeco.securities.ui.num
import com.fakeco.securities.ui.usd
import com.fakeco.securities.ui.whenText
import kotlin.math.roundToInt

private val WEB_TOOLS = mapOf(
    Role.SUPPORT to "Transcripts, tool calls and replies to customers are in the web app.",
    Role.OPERATIONS to "Queue messages, dead-letter replay, faults and runs are in the web app.",
    Role.COMPLIANCE to "To approve or reject a hold, use the web app.",
)

/** The frame of every staff home: top bar, the role's [content], and where the full tools are. */
@Composable
fun StaffHome(person: Person, onSwitchPerson: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    Scaffold(topBar = { AppTopBar("FakeCo Securities", person, onSwitchPerson) }) { inner ->
        Column(
            Modifier.fillMaxSize().padding(inner).verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            content()
            Muted(
                "This is a read-only view. ${WEB_TOOLS[person.role] ?: "The full staff tools are in the web app."}",
                Modifier.fillMaxWidth().padding(top = 4.dp),
            )
        }
    }
}

// Support

@Composable
fun SupportHome(conversations: Load<List<ConversationRow>>) {
    Section(conversations, "Conversations") { rows ->
        Panel("Recent conversations", padded = false) {
            if (rows.isEmpty()) Muted("No conversations yet.", Modifier.padding(16.dp))
            rows.forEachIndexed { i, c ->
                if (i > 0) Divider()
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(c.customerName, fontWeight = FontWeight.SemiBold)
                        Spacer(Modifier.width(6.dp))
                        Muted(c.customerId, mono = true)
                        Spacer(Modifier.weight(1f))
                        Muted(whenText(c.updatedAt))
                    }
                    Text(c.title, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        if (c.lastOutcome != null) Badge(label(c.lastOutcome), outcomeTone(c.lastOutcome)) else Muted("–")
                        if (c.hasNegativeFeedback) Badge("👎", Tone.BAD)
                        Muted("${c.messageCount} message${if (c.messageCount == 1) "" else "s"}", maxLines = 1)
                    }
                }
            }
        }
    }
}

private fun outcomeTone(outcome: String): Tone = when (outcome) {
    "ok" -> Tone.OK
    "tool_timeout_recovered" -> Tone.WARN
    "error", "context_overflow", "agent_bug" -> Tone.BAD
    else -> Tone.NEUTRAL
}

// Operations

@Composable
fun OperationsHome(services: Load<List<Service>>, queues: Load<List<Queue>>) {
    Muted("Refreshes every 5 s")
    Section(services, "Services") { rows ->
        val healthy = rows.count { it.healthy }
        Panel("Services", action = { Badge("$healthy/${rows.size} healthy", if (healthy == rows.size) Tone.OK else Tone.BAD) }, padded = false) {
            rows.sortedWith(compareBy<Service>({ it.healthy }, { it.name })).forEachIndexed { i, s ->
                if (i > 0) Divider()
                Row(
                    Modifier
                        .fillMaxWidth()
                        .background(if (s.healthy) Color.Transparent else palette().badSoft)
                        .padding(horizontal = 16.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.size(10.dp).background(if (s.healthy) palette().ok else palette().bad, CircleShape))
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text(s.name, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Muted(s.kind)
                    }
                    if (s.healthy) Muted("${num(s.latencyMs)} ms") else Text("down", color = palette().bad, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold)
                }
            }
        }
    }
    Section(queues, "Queues") { rows ->
        Panel("Queues", padded = false) {
            rows.forEachIndexed { i, q ->
                if (i > 0) Divider()
                Column(Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(q.queue, fontWeight = FontWeight.SemiBold)
                        if (q.consumer.isNotEmpty()) {
                            Spacer(Modifier.width(6.dp))
                            Muted("→ ${q.consumer}")
                        }
                    }
                    Row(Modifier.fillMaxWidth().padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Count("Ready", q.ready, false, Modifier.weight(1f))
                        Count("In flight", q.inflight, false, Modifier.weight(1f))
                        Count("Retry", q.retry, false, Modifier.weight(1f))
                        Count("Dead", q.dlq, q.dlq > 0, Modifier.weight(1f))
                    }
                }
            }
        }
    }
}

@Composable
private fun Count(label: String, value: Int, hot: Boolean, modifier: Modifier) {
    val p = palette()
    Column(
        modifier
            .background(if (hot) p.badSoft else p.neutralSoft, RoundedCornerShape(8.dp))
            .padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(num(value.toDouble()), fontWeight = FontWeight.Bold, color = if (hot) p.bad else MaterialTheme.colorScheme.onSurface)
        Text(label, style = MaterialTheme.typography.labelSmall, color = if (hot) p.bad else MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

// Compliance

@Composable
fun ComplianceHome(holds: Load<List<Hold>>) {
    Section(holds, "Held transfers") { rows ->
        if (rows.isEmpty()) {
            Panel("Held transfers") { Muted("No transfers are waiting for a decision.") }
        } else {
            Text("Held transfers (${rows.size})", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            rows.forEach { h -> HoldCard(h) }
        }
    }
}

@Composable
private fun HoldCard(h: Hold) {
    val risk = (h.riskScore * 100).roundToInt()
    Panel {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                "${usd(h.transfer.amount)} ${if (h.transfer.direction == "in") "deposit" else "withdrawal"}",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.weight(1f),
            )
            Badge("Risk $risk%", if (risk >= 75) Tone.BAD else if (risk >= 40) Tone.WARN else Tone.INFO)
        }
        Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(h.customer.name, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.width(6.dp))
            Muted(h.customer.id, mono = true)
        }
        Muted(
            "${h.transfer.id} · ${if (h.transfer.counterparty == "bank") "Bank" else "Card account"} · ticket ${h.ticketId} · ${whenText(h.transfer.createdAt)}",
            Modifier.padding(top = 2.dp),
        )
        Text(
            "Held: ${h.holdReason}",
            color = palette().warn,
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.padding(top = 8.dp).fillMaxWidth().background(palette().warnSoft, RoundedCornerShape(8.dp)).padding(10.dp),
        )
    }
}

// Shared pieces

/** A spinner on the first load, the error when there is no data, else [content] (error above it after a failed reload). */
@Composable
private fun <T> Section(load: Load<T>, title: String, content: @Composable (T) -> Unit) {
    ErrorBox(load.error?.let { "$title: $it" })
    val data = load.data
    when {
        data != null -> content(data)
        load.loading -> Loading()
    }
}

@Composable
private fun Panel(
    title: String? = null,
    action: (@Composable () -> Unit)? = null,
    padded: Boolean = true,
    content: @Composable ColumnScope.() -> Unit,
) {
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = CardDefaults.outlinedCardBorder(),
        modifier = Modifier.fillMaxWidth(),
    ) {
        // Unpadded panels hold rows with their own padding, so less space below the last one.
        Column(Modifier.padding(top = if (padded || title != null) 16.dp else 0.dp, bottom = if (padded) 16.dp else 4.dp)) {
            if (title != null) {
                Row(
                    Modifier.padding(horizontal = 16.dp).padding(bottom = if (padded) 12.dp else 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                    action?.invoke()
                }
            }
            Column(if (padded) Modifier.padding(horizontal = 16.dp) else Modifier, content = content)
        }
    }
}

@Composable
private fun Divider() = HorizontalDivider(color = MaterialTheme.colorScheme.outline)

@Composable
private fun Muted(text: String, modifier: Modifier = Modifier, mono: Boolean = false, maxLines: Int = Int.MAX_VALUE) {
    Text(
        text,
        maxLines = maxLines,
        overflow = TextOverflow.Ellipsis,
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        fontFamily = if (mono) FontFamily.Monospace else null,
        modifier = modifier,
    )
}

private enum class Tone { OK, WARN, BAD, INFO, NEUTRAL }

/** A pill like the web's Badge (badge-ok, badge-warn, ...). */
@Composable
private fun Badge(text: String, tone: Tone) {
    val p = palette()
    val (fg, bg) = when (tone) {
        Tone.OK -> p.ok to p.okSoft
        Tone.WARN -> p.warn to p.warnSoft
        Tone.BAD -> p.bad to p.badSoft
        Tone.INFO -> p.info to p.infoSoft
        Tone.NEUTRAL -> MaterialTheme.colorScheme.onSurfaceVariant to p.neutralSoft
    }
    Text(
        text,
        color = fg,
        style = MaterialTheme.typography.labelMedium,
        fontWeight = FontWeight.Bold,
        modifier = Modifier.background(bg, RoundedCornerShape(50)).padding(horizontal = 9.dp, vertical = 2.dp),
    )
}

/** "tool_timeout_recovered" → "Tool timeout recovered", like format.ts label(). */
private fun label(s: String): String = s.replace('_', ' ').replace('.', ' ').replaceFirstChar { it.uppercase() }

/** Status colors of the web app (--ok, --warn, --bad, --info and their -soft, --surface-2 in app.css). */
private class Palette(
    val ok: Color, val okSoft: Color,
    val warn: Color, val warnSoft: Color,
    val bad: Color, val badSoft: Color,
    val info: Color, val infoSoft: Color,
    val neutralSoft: Color,
)

private val LightPalette = Palette(
    Color(0xFF0F7A3D), Color(0xFFDCF5E6),
    Color(0xFF8A5A00), Color(0xFFFDF0CF),
    Color(0xFFB3261E), Color(0xFFFDE4E1),
    Color(0xFF14597A), Color(0xFFDFF1FA),
    Color(0xFFEEF1F7),
)

private val DarkPalette = Palette(
    Color(0xFF5FD68D), Color(0xFF123222),
    Color(0xFFF1C35A), Color(0xFF3A2D0C),
    Color(0xFFFF8B82), Color(0xFF421A18),
    Color(0xFF7CC8EC), Color(0xFF11303F),
    Color(0xFF202938),
)

@Composable
private fun palette(): Palette = if (isSystemInDarkTheme()) DarkPalette else LightPalette
