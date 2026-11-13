// The chat cards of SPEC 3.3, as the web's components/Cards.tsx draws them. Unknown cards draw nothing.
package com.fakeco.securities.ui.chat

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fakeco.securities.api.Card
import com.fakeco.securities.ui.Donut
import com.fakeco.securities.ui.num
import com.fakeco.securities.ui.usd

/** What a card's buttons do (CardActions in Cards.tsx). */
class CardActions(
    /** Send a message as if the user pressed a button (chip: true). */
    val send: (String) -> Unit,
    /** Put text in the message box without sending. */
    val fill: (String) -> Unit,
    /** Buttons are off while a reply is pending. */
    val disabled: Boolean,
    /** Only the newest confirm card has live buttons. */
    val confirmLive: Boolean,
)

@Composable
fun CardView(card: Card, actions: CardActions) {
    val off = actions.disabled
    when (card) {
        is Card.Allocation -> ChatCard {
            CardTitle("Allocation")
            Donut(card.items, compact = true)
        }
        is Card.Trades -> ChatCard {
            CardTitle("Trades")
            if (card.items.isEmpty()) Text("No trades.", color = MaterialTheme.colorScheme.onSurfaceVariant)
            card.items.forEachIndexed { i, t ->
                if (i > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outline)
                Row(
                    Modifier
                        .fillMaxWidth()
                        .heightIn(min = 48.dp)
                        .clickable(enabled = !off, onClickLabel = "Change this trade") { actions.fill("Change trade ${t.id} to") }
                        .padding(horizontal = 4.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("${t.side.replaceFirstChar { it.uppercase() }} ${num(t.quantity)} ${t.symbol}", fontWeight = FontWeight.SemiBold)
                        Text(t.id, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Badge(t.status)
                }
            }
            if (card.items.isNotEmpty()) {
                Text(
                    "Tap a trade to change it.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 6.dp),
                )
            }
        }
        Card.TransferForm -> TransferForm(actions)
        is Card.Confirm -> ConfirmCard(card, actions)
        is Card.RebalancePlan -> ChatCard {
            CardTitle("Rebalance plan")
            val muted = MaterialTheme.colorScheme.onSurfaceVariant
            Row(Modifier.padding(vertical = 4.dp)) {
                Text("Asset class", Modifier.weight(2f), color = muted, style = MaterialTheme.typography.labelMedium)
                Text("From", Modifier.weight(1f), color = muted, style = MaterialTheme.typography.labelMedium, textAlign = TextAlign.End)
                Text("To", Modifier.weight(1f), color = muted, style = MaterialTheme.typography.labelMedium, textAlign = TextAlign.End)
            }
            for (m in card.moves) {
                HorizontalDivider(color = MaterialTheme.colorScheme.outline)
                Row(Modifier.padding(vertical = 6.dp)) {
                    Text(m.assetClass, Modifier.weight(2f))
                    Text("${num(m.from)}%", Modifier.weight(1f), textAlign = TextAlign.End)
                    Text("${num(m.to)}%", Modifier.weight(1f), fontWeight = FontWeight.Bold, textAlign = TextAlign.End)
                }
            }
        }
        is Card.Ticket -> ChatCard {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(card.ticketId, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                Text(card.kind.replaceFirstChar { it.uppercase() }, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Badge(card.state)
            }
            OutlinedButton(
                onClick = { actions.send("Check ticket ${card.ticketId}") },
                enabled = !off,
                contentPadding = SmallButtonPadding,
                modifier = Modifier.padding(top = 8.dp),
            ) { Text("Where is it?") }
        }
        is Card.Chips -> ChipRow(card.options, enabled = !off, onClick = actions.send)
        is Card.Valuations -> ChatCard {
            Text("Valued ${card.count} holdings", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(usd(card.total), fontSize = 22.sp, fontWeight = FontWeight.Bold)
        }
        is Card.Unknown -> Unit
    }
}

private val SmallButtonPadding = PaddingValues(horizontal = 14.dp, vertical = 4.dp)

/** A card box (.ccard): surface, border, 12 dp corners, at most 460 dp wide. */
@Composable
fun ChatCard(
    modifier: Modifier = Modifier,
    border: BorderStroke = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
    content: @Composable ColumnScope.() -> Unit,
) {
    Surface(
        modifier = modifier.widthIn(max = 460.dp).fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        border = border,
        color = MaterialTheme.colorScheme.surface,
        shadowElevation = 1.dp,
    ) {
        Column(Modifier.padding(12.dp), content = content)
    }
}

@Composable
private fun CardTitle(text: String) {
    Text(text, fontWeight = FontWeight.Bold, fontSize = 15.sp, modifier = Modifier.padding(bottom = 8.dp))
}

/** Pill buttons that send their text (.chips). */
@Composable
fun ChipRow(options: List<String>, enabled: Boolean, onClick: (String) -> Unit, modifier: Modifier = Modifier, center: Boolean = false) {
    FlowRow(
        modifier,
        horizontalArrangement = Arrangement.spacedBy(8.dp, if (center) Alignment.CenterHorizontally else Alignment.Start),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for (o in options) {
            val primary = MaterialTheme.colorScheme.primary
            Text(
                o,
                color = primary,
                fontWeight = FontWeight.SemiBold,
                fontSize = 14.sp,
                modifier = Modifier
                    .alpha(if (enabled) 1f else 0.5f)
                    .heightIn(min = 36.dp)
                    .clip(Pill)
                    .background(MaterialTheme.colorScheme.primaryContainer)
                    .border(1.dp, primary, Pill)
                    .clickable(enabled = enabled, role = Role.Button) { onClick(o) }
                    .padding(horizontal = 14.dp, vertical = 8.dp),
                textAlign = TextAlign.Center,
            )
        }
    }
}

private val Pill = RoundedCornerShape(999.dp)

@Composable
private fun TransferForm(a: CardActions) {
    var withdraw by rememberSaveable { mutableStateOf(false) }
    var amount by rememberSaveable { mutableStateOf("250") }
    val value = amount.toDoubleOrNull()
    val ok = value != null && value.isFinite() && value > 0
    ChatCard {
        CardTitle("Transfer money")
        // Selected like the web's .seg: accent-soft background, accent text.
        val segColors = SegmentedButtonDefaults.colors(
            activeContainerColor = MaterialTheme.colorScheme.primaryContainer,
            activeContentColor = MaterialTheme.colorScheme.primary,
            activeBorderColor = MaterialTheme.colorScheme.outline,
            inactiveBorderColor = MaterialTheme.colorScheme.outline,
        )
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
            SegmentedButton(selected = !withdraw, onClick = { withdraw = false }, shape = SegmentedButtonDefaults.itemShape(0, 2), colors = segColors) {
                Text("Add money")
            }
            SegmentedButton(selected = withdraw, onClick = { withdraw = true }, shape = SegmentedButtonDefaults.itemShape(1, 2), colors = segColors) {
                Text("Withdraw")
            }
        }
        OutlinedTextField(
            value = amount,
            onValueChange = { amount = it },
            label = { Text("Amount (USD)") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
            modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
        )
        Spacer(Modifier.padding(top = 8.dp))
        Button(
            onClick = { if (ok) a.send(transferMessage(withdraw, value!!)) },
            enabled = ok && !a.disabled,
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("${if (withdraw) "Withdraw" else "Add"} ${if (ok) usd(value) else ""}".trim())
        }
    }
}

/** "Add $250.00 to my account." or "Withdraw $250.00 from my account." (SPEC 3.3). */
fun transferMessage(withdraw: Boolean, amount: Double): String {
    val money = "$" + String.format(java.util.Locale.US, "%.2f", amount)
    return if (withdraw) "Withdraw $money from my account." else "Add $money to my account."
}

@Composable
private fun ConfirmCard(card: Card.Confirm, a: CardActions) {
    val live = a.confirmLive && !a.disabled
    ChatCard(
        modifier = Modifier.alpha(if (a.confirmLive) 1f else 0.75f),
        border = BorderStroke(1.dp, if (a.confirmLive) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 8.dp)) {
            Text(card.title, fontWeight = FontWeight.Bold, fontSize = 15.sp, modifier = Modifier.weight(1f, fill = false))
            Badge("pending", card.kind.replaceFirstChar { it.uppercase() })
        }
        for (line in card.lines) {
            Text("•  $line", color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = 4.dp, bottom = 2.dp))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
            Button(onClick = { a.send("Confirm") }, enabled = live, colors = ButtonDefaults.buttonColors()) { Text("Confirm") }
            OutlinedButton(onClick = { a.send("Cancel") }, enabled = live) { Text("Cancel") }
        }
    }
}
