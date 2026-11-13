// The Concierge chat screen, drawn from a ChatUiState (see ChatViewModel.kt). Matches the web's
// pages/customer/Chat.tsx in its phone layout: a conversation list and a chat view.
package com.fakeco.securities.ui.chat

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalInspectionMode
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fakeco.securities.api.ConversationSummary
import com.fakeco.securities.api.Message
import com.fakeco.securities.api.Person
import com.fakeco.securities.ui.AppTopBar
import com.fakeco.securities.ui.ErrorBox
import com.fakeco.securities.ui.Loading
import com.fakeco.securities.ui.whenText

/** The five starter chips of a new conversation: label and the message it sends (SPEC 3.3). */
val STARTERS: List<Pair<String, String>> = listOf(
    "Show my portfolio" to "Show my portfolio",
    "Show my pending trades" to "Show my pending trades",
    "Transfer money" to "Transfer money",
    "Rebalance my portfolio" to "Rebalance my portfolio",
    "Value every holding" to "What is each of my investments worth right now?",
)

/** What the screen's buttons do; the defaults do nothing (screenshot tests). */
class ChatCallbacks(
    val onBack: () -> Unit = {},
    val onSwitchPerson: () -> Unit = {},
    val onShowList: () -> Unit = {},
    val onShowChat: () -> Unit = {},
    /** Opens a conversation; null starts a new one. */
    val onOpen: (String?) -> Unit = {},
    val onDraftChange: (String) -> Unit = {},
    val onSend: (text: String, chip: Boolean) -> Unit = { _, _ -> },
    val onFill: (String) -> Unit = {},
    val onRetry: () -> Unit = {},
    val onRate: (messageId: Long, rating: String) -> Unit = { _, _ -> },
)

/** [nowMillis] is the current time, for the waiting bubble's seconds. */
@Composable
fun ChatScreen(state: ChatUiState, person: Person?, nowMillis: Long, callbacks: ChatCallbacks) {
    Scaffold(
        topBar = {
            AppTopBar("Concierge", person, callbacks.onSwitchPerson) {
                IconButton(onClick = callbacks.onBack) { Icon(BackIcon, contentDescription = "Back") }
            }
        },
        containerColor = MaterialTheme.colorScheme.background,
    ) { padding ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(padding)
                .consumeWindowInsets(padding)
                .imePadding(),
        ) {
            HorizontalDivider(color = MaterialTheme.colorScheme.outline)
            if (state.showingList) {
                ConversationList(state, callbacks)
            } else {
                ChatToolbar(state.title, callbacks)
                MessageList(state, nowMillis, callbacks, Modifier.weight(1f))
                Composer(state, callbacks)
            }
        }
    }
}

@Composable
private fun ChatToolbar(title: String, callbacks: ChatCallbacks) {
    Row(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.surface)
            .padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        OutlinedButton(onClick = callbacks.onShowList, contentPadding = SmallPadding) { Text("☰ Chats") }
        Text(title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        OutlinedButton(onClick = { callbacks.onOpen(null) }, contentPadding = SmallPadding) { Text("New") }
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outline)
}

private val SmallPadding = PaddingValues(horizontal = 12.dp, vertical = 2.dp)

@Composable
private fun ConversationList(state: ChatUiState, callbacks: ChatCallbacks) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 6.dp)) {
                Text("Conversations", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                Button(onClick = { callbacks.onOpen(null) }, contentPadding = SmallPadding) { Text("New chat") }
            }
        }
        state.conversationsError?.let { item { ErrorBox(it) } }
        val list = state.conversations
        when {
            list == null && state.conversationsError == null -> item { Loading() }
            list?.isEmpty() == true -> item { Text("No conversations yet.", color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
        items(list.orEmpty(), key = { it.id }) { c -> ConversationRow(c, current = c.id == state.conversationId) { callbacks.onOpen(c.id) } }
    }
}

@Composable
private fun ConversationRow(c: ConversationSummary, current: Boolean, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(10.dp),
        color = if (current) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, if (current) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
            Text(c.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                "${c.messageCount} messages · ${whenText(c.updatedAt)}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun MessageList(state: ChatUiState, nowMillis: Long, callbacks: ChatCallbacks, modifier: Modifier) {
    if (state.empty) {
        Box(modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            Column(Modifier.padding(16.dp)) {
                ErrorBox(state.loadError, Modifier.padding(bottom = 16.dp))
                Welcome(enabled = !state.waiting) { callbacks.onSend(it, true) }
            }
        }
        return
    }
    val listState = rememberLazyListState()
    val liveConfirm = state.liveConfirmId
    // Keep the newest message in view, as the web app scrolls to the bottom.
    LaunchedEffect(state.messages.size, state.pendingUser, state.phase::class) {
        val n = listState.layoutInfo.totalItemsCount
        if (n > 0) {
            listState.scrollToItem(n - 1)
            listState.scrollBy(100_000f)
        }
    }
    LazyColumn(
        modifier.fillMaxWidth(),
        state = listState,
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        state.loadError?.let { item { ErrorBox(it) } }
        if (state.loadingConversation) item { Loading() }
        items(state.messages, key = { it.id }) { m ->
            val actions = CardActions(
                send = { callbacks.onSend(it, true) },
                fill = callbacks.onFill,
                disabled = state.waiting,
                confirmLive = liveConfirm == m.id,
            )
            MessageRow(m, actions, state.traceUrl(m), callbacks.onRate)
        }
        state.pendingUser?.let { p ->
            item(key = "pending") { Side(user = true) { Bubble(BubbleKind.USER) { MessageText(p.text) } } }
        }
        when (val phase = state.phase) {
            is Phase.Waiting -> item(key = "waiting") {
                Side(user = false) { WaitingBubble(((nowMillis - phase.sinceMillis) / 1000).toInt().coerceAtLeast(0)) }
            }
            is Phase.Failed -> if (state.pendingUser != null) {
                item(key = "failed") { Side(user = false) { ErrorBubble(phase.error, callbacks.onRetry) } }
            }
            Phase.Idle -> Unit
        }
    }
}

@Composable
private fun Welcome(enabled: Boolean, onStarter: (String) -> Unit) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Hi, I’m your FakeCo Concierge", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center)
        Text(
            "Ask about your portfolio, trades and transfers, or start with one of these.",
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
        ChipRow(STARTERS.map { it.first }, enabled, onClick = { label -> onStarter(STARTERS.first { it.first == label }.second) }, center = true)
    }
}

/** One message: its bubble, its cards, and for assistant answers the feedback row. */
@Composable
private fun MessageRow(m: Message, actions: CardActions, traceUrl: String?, onRate: (Long, String) -> Unit) {
    Side(user = m.role == "user") {
        if (m.text.isNotEmpty()) {
            val kind = when (m.role) {
                "user" -> BubbleKind.USER
                "support" -> BubbleKind.SUPPORT
                else -> BubbleKind.ASSISTANT
            }
            Bubble(kind) {
                if (kind == BubbleKind.SUPPORT) {
                    Text(
                        "Support" + (m.author?.let { " · $it" } ?: ""),
                        color = chatColors().warn,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.5.sp,
                        modifier = Modifier.padding(bottom = 2.dp),
                    )
                }
                MessageText(m.text)
            }
        }
        for (card in m.cards) CardView(card, actions)
        if (m.role == "assistant" && m.id > 0) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Thumb(ThumbUpIcon, "Good answer", pressed = m.feedback == "up", bad = false) { onRate(m.id, "up") }
                Thumb(ThumbDownIcon, "Bad answer", pressed = m.feedback == "down", bad = true) { onRate(m.id, "down") }
                if (traceUrl != null) {
                    val uri = LocalUriHandler.current
                    TextButton(onClick = { runCatching { uri.openUri(traceUrl) } }, contentPadding = SmallPadding) {
                        Text("View trace", fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

/** A message column: at most 92 % of the width, on the right for the user, on the left otherwise. */
@Composable
private fun Side(user: Boolean, content: @Composable ColumnScope.() -> Unit) {
    Box(Modifier.fillMaxWidth(), contentAlignment = if (user) Alignment.CenterEnd else Alignment.CenterStart) {
        Column(
            Modifier.fillMaxWidth(0.92f).widthIn(max = 680.dp),
            horizontalAlignment = if (user) Alignment.End else Alignment.Start,
            verticalArrangement = Arrangement.spacedBy(6.dp),
            content = content,
        )
    }
}

private enum class BubbleKind { USER, ASSISTANT, SUPPORT, ERROR }

@Composable
private fun Bubble(kind: BubbleKind, content: @Composable ColumnScope.() -> Unit) {
    val c = chatColors()
    val scheme = MaterialTheme.colorScheme
    val (bg, fg, border) = when (kind) {
        BubbleKind.USER -> Triple(c.bubbleUser, Color.White, null)
        BubbleKind.ASSISTANT -> Triple(c.surface2, scheme.onSurface, scheme.outline)
        BubbleKind.SUPPORT -> Triple(c.bubbleSupport, scheme.onSurface, c.bubbleSupportBorder)
        BubbleKind.ERROR -> Triple(c.badSoft, c.bad, c.bad)
    }
    val shape = if (kind == BubbleKind.USER) {
        RoundedCornerShape(16.dp, 16.dp, 4.dp, 16.dp)
    } else {
        RoundedCornerShape(16.dp, 16.dp, 16.dp, 4.dp)
    }
    Surface(shape = shape, color = bg, contentColor = fg, border = border?.let { BorderStroke(1.dp, it) }) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp), content = content)
    }
}

/** "The Concierge is thinking…", then after 8 s "Still working… N s". */
@Composable
fun WaitingBubble(seconds: Int) {
    Bubble(BubbleKind.ASSISTANT) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            TypingDots()
            Text(waitingText(seconds))
        }
    }
}

fun waitingText(seconds: Int): String =
    if (seconds < 8) "The Concierge is thinking…" else "Still working… $seconds s. Hard questions can take up to a minute."

/** Three dots, one lit at a time. Still in previews and screenshot tests (LocalInspectionMode), where an endless animation never settles. */
@Composable
private fun TypingDots() {
    val phase = if (LocalInspectionMode.current) {
        0f
    } else {
        val t = rememberInfiniteTransition(label = "dots")
        t.animateFloat(0f, 3f, infiniteRepeatable(tween(1200), RepeatMode.Restart), label = "dots").value
    }
    val color = MaterialTheme.colorScheme.onSurfaceVariant
    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        repeat(3) { i ->
            val lit = phase.toInt() == i
            Box(Modifier.size(7.dp).alpha(if (lit) 1f else 0.4f).background(color, CircleShape))
        }
    }
}

@Composable
private fun ErrorBubble(error: String, onRetry: () -> Unit) {
    Bubble(BubbleKind.ERROR) {
        Text("The Concierge could not answer.", fontWeight = FontWeight.Bold)
        Text(error, fontSize = 13.sp, modifier = Modifier.padding(top = 4.dp))
        Spacer(Modifier.height(8.dp))
        OutlinedButton(onClick = onRetry, contentPadding = SmallPadding, border = BorderStroke(1.dp, chatColors().bad)) {
            Text("Try again", color = chatColors().bad)
        }
    }
}

@Composable
private fun Thumb(icon: ImageVector, label: String, pressed: Boolean, bad: Boolean, onClick: () -> Unit) {
    val c = chatColors()
    val scheme = MaterialTheme.colorScheme
    val tint = when {
        !pressed -> scheme.onSurfaceVariant
        bad -> c.bad
        else -> scheme.primary
    }
    val shape = RoundedCornerShape(8.dp)
    Box(
        Modifier
            .size(36.dp)
            .clip(shape)
            .then(if (pressed) Modifier.background(if (bad) c.badSoft else scheme.primaryContainer).border(1.dp, tint, shape) else Modifier)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics {
                contentDescription = label
                selected = pressed
            },
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(18.dp))
    }
}

@Composable
private fun Composer(state: ChatUiState, callbacks: ChatCallbacks) {
    // The composer keeps its own cursor; a draft set from outside (a trade row) puts it at the end.
    var field by remember { mutableStateOf(TextFieldValue(state.draft, TextRange(state.draft.length))) }
    if (field.text != state.draft) field = TextFieldValue(state.draft, TextRange(state.draft.length))
    val focus = remember { FocusRequester() }
    LaunchedEffect(state.focusRequest) { if (state.focusRequest > 0) runCatching { focus.requestFocus() } }
    val canSend = !state.waiting && state.draft.isNotBlank()
    HorizontalDivider(color = MaterialTheme.colorScheme.outline)
    Row(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.surface)
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        OutlinedTextField(
            value = field,
            onValueChange = {
                field = it
                callbacks.onDraftChange(it.text)
            },
            placeholder = { Text("Message the Concierge…") },
            enabled = !state.waiting,
            maxLines = 5,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { if (canSend) callbacks.onSend(state.draft, false) }),
            modifier = Modifier
                .weight(1f)
                .focusRequester(focus)
                .semantics { contentDescription = "Message" },
        )
        Button(onClick = { callbacks.onSend(state.draft, false) }, enabled = canSend, modifier = Modifier.height(56.dp)) {
            Text("Send")
        }
    }
}
