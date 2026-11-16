// State and logic of the Concierge chat, as in the web app (web/src/pages/customer/Chat.tsx).
// The composables in ChatScreen.kt only draw a ChatUiState and call back; this class talks to the API.
package com.fakeco.securities.ui.chat

import androidx.lifecycle.ViewModel
import com.fakeco.securities.api.ApiClient
import com.fakeco.securities.api.AppConfig
import com.fakeco.securities.api.Card
import com.fakeco.securities.api.ChatResult
import com.fakeco.securities.api.Conversation
import com.fakeco.securities.api.ConversationSummary
import com.fakeco.securities.api.Message
import com.fakeco.securities.ui.POLL_MS
import io.opentelemetry.api.trace.SpanContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Instant
import java.util.concurrent.TimeUnit

/** The calls the chat makes; [ApiClient.asChatBackend] is the real one. */
interface ChatBackend {
    suspend fun config(): AppConfig
    suspend fun conversations(): List<ConversationSummary>
    suspend fun conversation(id: String): Conversation
    suspend fun chat(conversationId: String?, message: String, chip: Boolean): ChatResult
    suspend fun feedback(messageId: Long, rating: String)
}

fun ApiClient.asChatBackend(): ChatBackend = object : ChatBackend {
    override suspend fun config() = this@asChatBackend.config()
    override suspend fun conversations() = this@asChatBackend.conversations()
    override suspend fun conversation(id: String) = this@asChatBackend.conversation(id)
    override suspend fun chat(conversationId: String?, message: String, chip: Boolean) =
        this@asChatBackend.chat(conversationId, message, chip)
    override suspend fun feedback(messageId: Long, rating: String) {
        this@asChatBackend.feedback(messageId, rating)
    }
}

/** A message the user sent that has no answer yet. [chip] is true when it came from a button. */
data class PendingUser(val text: String, val chip: Boolean)

sealed interface Phase {
    data object Idle : Phase

    /** A POST /api/chat is running since [sinceMillis] (epoch ms). */
    data class Waiting(val sinceMillis: Long) : Phase

    /** The last send failed; the error bubble shows [error] and "Try again". */
    data class Failed(val error: String) : Phase
}

data class ChatUiState(
    /** True while the conversation list is shown instead of the chat. */
    val showingList: Boolean = false,
    val conversations: List<ConversationSummary>? = null,
    val conversationsError: String? = null,
    val conversationId: String? = null,
    val messages: List<Message> = emptyList(),
    val loadingConversation: Boolean = false,
    val loadError: String? = null,
    val pendingUser: PendingUser? = null,
    val phase: Phase = Phase.Idle,
    val draft: String = "",
    /** Goes up when the composer should take focus (a trade row filled it). */
    val focusRequest: Int = 0,
    /** Null, or a URL template with {trace_id} for the "View trace" link. */
    val traceUrlTemplate: String? = null,
) {
    val waiting: Boolean get() = phase is Phase.Waiting

    val title: String get() = conversations?.firstOrNull { it.id == conversationId }?.title ?: "New conversation"

    /** A new conversation: the welcome text and the starter chips. */
    val empty: Boolean get() = messages.isEmpty() && pendingUser == null && !loadingConversation

    /** The message whose confirm card has live buttons, or null. */
    val liveConfirmId: Long? get() = if (pendingUser != null) null else liveConfirmId(messages)

    fun traceUrl(m: Message): String? {
        val template = traceUrlTemplate ?: return null
        val id = m.traceId ?: return null
        return template.replace("{trace_id}", id)
    }
}

/**
 * The newest confirm card is live until the user answers it: the newest message with a confirm
 * card, unless a user message came after it.
 */
fun liveConfirmId(messages: List<Message>): Long? {
    for (m in messages.asReversed()) {
        if (m.role == "user") return null
        if (m.cards.any { it is Card.Confirm }) return m.id
    }
    return null
}

/** Emits the user feedback record; [UserFeedback.record] is the real one. */
fun interface FeedbackRecorder {
    /**
     * [span] is the client span of POST /api/chat that fetched the rated answer and [spanEndNanos]
     * its end, both null when this screen did not fetch it (the answer came from history).
     */
    fun record(conversationId: String, rating: String, tappedAtNanos: Long, span: SpanContext?, spanEndNanos: Long?)
}

class ChatViewModel(
    private val backend: ChatBackend,
    initialConversationId: String?,
    private val recorder: FeedbackRecorder = FeedbackRecorder(UserFeedback::record),
    private val clock: () -> Long = System::currentTimeMillis,
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate),
) : ViewModel() {
    private val _state = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = _state.asStateFlow()

    /** Goes up when the user opens another conversation: late answers for the old one are dropped. */
    private var epoch = 0

    /** Goes up on open and on every send: a poll that started before is dropped. */
    private var generation = 0

    /** The client span of each answer this screen fetched, by message id. */
    private val answerSpans = mutableMapOf<Long, Pair<SpanContext, Long>>()

    init {
        scope.launch {
            val url = runCatching { backend.config().honeycombTraceUrl }.getOrNull()
            _state.update { it.copy(traceUrlTemplate = url?.ifEmpty { null }) }
        }
        loadConversations()
        open(initialConversationId)
    }

    override fun onCleared() {
        scope.cancel()
    }

    fun loadConversations() {
        scope.launch {
            try {
                val list = backend.conversations()
                _state.update { it.copy(conversations = list, conversationsError = null) }
            } catch (e: Exception) {
                if (e is CancellationException) throw e
                _state.update { it.copy(conversationsError = e.message ?: e.toString()) }
            }
        }
    }

    fun showList() {
        _state.update { it.copy(showingList = true) }
        loadConversations()
    }

    fun showChat() {
        _state.update { it.copy(showingList = false) }
    }

    /** Opens a conversation, or a new one when [id] is null. */
    fun open(id: String?) {
        val myEpoch = ++epoch
        generation++
        _state.update {
            it.copy(
                showingList = false,
                conversationId = id,
                messages = emptyList(),
                pendingUser = null,
                phase = Phase.Idle,
                loadError = null,
                loadingConversation = id != null,
            )
        }
        if (id == null) return
        scope.launch {
            try {
                val c = backend.conversation(id)
                if (epoch != myEpoch) return@launch
                _state.update { it.copy(messages = c.messages, loadingConversation = false) }
            } catch (e: Exception) {
                if (e is CancellationException) throw e
                if (epoch != myEpoch) return@launch
                _state.update { it.copy(loadError = e.message ?: e.toString(), loadingConversation = false) }
            }
        }
    }

    fun setDraft(text: String) {
        _state.update { it.copy(draft = text) }
    }

    /** A trade row: put text in the composer without sending. */
    fun fill(text: String) {
        _state.update { it.copy(draft = "$text ", focusRequest = it.focusRequest + 1) }
    }

    /** Sends [text]; [chip] is true when it came from a button, false when typed. */
    fun send(text: String, chip: Boolean) {
        val body = text.trim()
        val s = _state.value
        if (body.isEmpty() || s.waiting) return
        val myEpoch = epoch
        generation++
        _state.update { it.copy(pendingUser = PendingUser(body, chip), phase = Phase.Waiting(clock()), draft = "") }
        scope.launch {
            val result = try {
                backend.chat(s.conversationId, body, chip)
            } catch (e: Exception) {
                if (e is CancellationException) throw e
                if (epoch == myEpoch) _state.update { it.copy(phase = Phase.Failed(e.message ?: e.toString())) }
                return@launch
            }
            if (epoch != myEpoch) return@launch
            val res = result.response
            val span = result.clientSpan
            if (span != null && span.isValid && result.clientSpanEndEpochNanos > 0) {
                answerSpans[res.message.id] = span to result.clientSpanEndEpochNanos
            }
            _state.update { it.copy(conversationId = res.conversationId) }
            // The user's message is now on the server; show it with the reply.
            val messages = try {
                val c = backend.conversation(res.conversationId)
                if (c.messages.any { it.id == res.message.id }) c.messages else c.messages + res.message
            } catch (e: Exception) {
                if (e is CancellationException) throw e
                val mine = Message(id = -clock(), role = "user", text = body, createdAt = Instant.ofEpochMilli(clock()).toString())
                _state.value.messages + mine + res.message
            }
            if (epoch != myEpoch) return@launch
            _state.update { it.copy(messages = messages, pendingUser = null, phase = Phase.Idle) }
            loadConversations()
        }
    }

    /** "Try again" on the error bubble: sends the failed message again, as it was sent. */
    fun retry() {
        val p = _state.value.pendingUser ?: return
        if (_state.value.phase is Phase.Failed) send(p.text, p.chip)
    }

    /** Thumbs up or down on an assistant message; rolls back if the server does not take it. */
    fun rate(messageId: Long, rating: String) {
        val conversationId = _state.value.conversationId ?: return
        val before = _state.value.messages.firstOrNull { it.id == messageId } ?: return
        val tappedAt = TimeUnit.MILLISECONDS.toNanos(clock())
        // A poll that runs while the server stores the rating could bring the old one back.
        generation++
        setFeedback(messageId, rating)
        scope.launch {
            try {
                backend.feedback(messageId, rating)
            } catch (e: Exception) {
                if (e is CancellationException) throw e
                generation++
                setFeedback(messageId, before.feedback)
                return@launch
            }
            generation++
            val span = answerSpans[messageId]
            recorder.record(conversationId, rating, tappedAt, span?.first, span?.second)
        }
    }

    private fun setFeedback(messageId: Long, rating: String?) {
        _state.update { s -> s.copy(messages = s.messages.map { if (it.id == messageId) it.copy(feedback = rating) else it }) }
    }

    /** Polls the open conversation for support replies while the chat is idle. Run while the screen is visible. */
    suspend fun pollWhileVisible() {
        while (true) {
            delay(POLL_MS)
            pollOnce()
        }
    }

    /** One poll: picks up messages written by support since the last load. */
    suspend fun pollOnce() {
        val s = _state.value
        val id = s.conversationId ?: return
        if (s.phase != Phase.Idle || s.loadingConversation) return
        val myGeneration = generation
        val c = try {
            backend.conversation(id)
        } catch (e: Exception) {
            if (e is CancellationException) throw e
            return // try again on the next tick
        }
        if (generation != myGeneration || _state.value.phase != Phase.Idle) return
        _state.update { it.copy(messages = c.messages) }
    }
}
