// The customer dashboard, drawn from demo-system/web/src/pages/customer/Dashboard.tsx. Stateless:
// CustomerHomeFragment loads the data and passes it in, so screenshot tests render it directly.
package com.fakeco.securities.ui.customer

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.fakeco.securities.api.ConversationSummary
import com.fakeco.securities.api.Notification
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Summary
import com.fakeco.securities.ui.AppTopBar
import com.fakeco.securities.ui.Donut
import com.fakeco.securities.ui.ErrorBox
import com.fakeco.securities.ui.Load
import com.fakeco.securities.ui.Loading
import com.fakeco.securities.ui.usd
import com.fakeco.securities.ui.whenText

/** How many notifications the dashboard lists, as in the web app. */
private const val NOTIFICATIONS_SHOWN = 8

/** How many recent conversations the dashboard lists. */
private const val CONVERSATIONS_SHOWN = 5

@Composable
fun CustomerHome(
    person: Person?,
    summary: Load<Summary>,
    conversations: Load<List<ConversationSummary>>,
    notifications: Load<List<Notification>>,
    onSwitchPerson: () -> Unit,
    onAskConcierge: () -> Unit,
    onOpenConversation: (String) -> Unit,
) {
    Scaffold(topBar = { AppTopBar("FakeCo Securities", person, onSwitchPerson) }) { inner ->
        LazyColumn(
            Modifier.fillMaxSize().padding(inner),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            section(summary, "Balances") { s ->
                Panel {
                    Text("Total value", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(usd(s.account.totalValue), style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
                    Spacer(Modifier.height(12.dp))
                    Row(Modifier.fillMaxWidth()) {
                        Stat("Invested", usd(s.account.investedValue), Modifier.weight(1f))
                        Stat("Cash", usd(s.account.cashBalance), Modifier.weight(1f))
                        Stat("Wallet", usd(s.account.walletBalance), Modifier.weight(1f))
                    }
                    Spacer(Modifier.height(8.dp))
                    Muted("Account ${s.account.id}")
                }
            }
            item {
                Button(onClick = onAskConcierge, modifier = Modifier.fillMaxWidth().height(56.dp)) {
                    Text("Ask the Concierge", style = MaterialTheme.typography.titleMedium)
                }
            }
            summary.data?.let { s ->
                item {
                    Panel("Allocation") {
                        if (s.allocation.isEmpty()) Muted("No holdings yet.") else Donut(s.allocation, compact = true)
                    }
                }
            }
            section(conversations, "Recent conversations") { list ->
                Panel("Recent conversations", padded = false) {
                    if (list.isEmpty()) {
                        Muted("No conversations yet. Ask the Concierge anything about your account.", Modifier.padding(16.dp))
                    }
                    list.take(CONVERSATIONS_SHOWN).forEachIndexed { i, c ->
                        if (i > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outline)
                        Column(
                            Modifier.fillMaxWidth().clickable { onOpenConversation(c.id) }.padding(horizontal = 16.dp, vertical = 10.dp),
                        ) {
                            Text(c.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Muted("${c.messageCount} message${if (c.messageCount == 1) "" else "s"} · ${whenText(c.updatedAt)}")
                        }
                    }
                }
            }
            section(notifications, "Notifications") { list ->
                Panel("Notifications") {
                    if (list.isEmpty()) Muted("Nothing yet.")
                    list.take(NOTIFICATIONS_SHOWN).forEachIndexed { i, n ->
                        if (i > 0) HorizontalDivider(Modifier.padding(vertical = 8.dp), color = MaterialTheme.colorScheme.outline)
                        Row(verticalAlignment = Alignment.Top) {
                            Text(n.text, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                            Spacer(Modifier.width(12.dp))
                            Muted(whenText(n.createdAt))
                        }
                    }
                }
            }
        }
    }
}

/**
 * One loaded part of the screen: a spinner on the first load, the error when there is no data,
 * else [content] (with the error above it when a reload failed), like the web's Async.
 */
private fun <T> LazyListScope.section(load: Load<T>, title: String, content: @Composable (T) -> Unit) {
    item {
        val data = load.data
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ErrorBox(load.error?.let { "$title: $it" })
            when {
                data != null -> content(data)
                load.loading -> Loading()
            }
        }
    }
}

@Composable
private fun Panel(title: String? = null, padded: Boolean = true, content: @Composable ColumnScope.() -> Unit) {
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = CardDefaults.outlinedCardBorder(),
        modifier = Modifier.fillMaxWidth(),
    ) {
        // Unpadded panels hold rows with their own padding, so less space below the last one.
        Column(Modifier.padding(top = 16.dp, bottom = if (padded) 16.dp else 4.dp)) {
            if (title != null) {
                Text(
                    title,
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(horizontal = 16.dp).padding(bottom = if (padded) 12.dp else 4.dp),
                )
            }
            Column(if (padded) Modifier.padding(horizontal = 16.dp) else Modifier, content = content)
        }
    }
}

@Composable
private fun Stat(label: String, value: String, modifier: Modifier = Modifier) {
    Column(modifier) {
        Muted(label)
        Text(value, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun Muted(text: String, modifier: Modifier = Modifier) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = modifier)
}
