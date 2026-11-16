package com.fakeco.securities.ui.chat

import com.fakeco.securities.api.ApiError
import com.fakeco.securities.api.AppConfig
import com.fakeco.securities.api.Card
import com.fakeco.securities.api.ChatResponse
import com.fakeco.securities.api.ChatResult
import com.fakeco.securities.api.Conversation
import com.fakeco.securities.api.ConversationSummary
import com.fakeco.securities.api.Message
import io.opentelemetry.api.common.AttributeKey
import io.opentelemetry.api.trace.SpanContext
import io.opentelemetry.api.trace.TraceFlags
import io.opentelemetry.api.trace.TraceState
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private fun msg(id: Long, role: String, text: String = "", vararg cards: Card, feedback: String? = null) =
    Message(id = id, role = role, text = text, cards = cards.toList(), feedback = feedback)

private val CONFIRM = Card.Confirm("transfer", "Deposit $250.00", listOf("From your bank account"))

/** In-memory server: conversations by id; [chatReplies] answers POST /api/chat in order. */
private class FakeBackend : ChatBackend {
    val conversations = mutableMapOf<String, MutableList<Message>>()
    val chatCalls = mutableListOf<Triple<String?, String, Boolean>>()
    val chatReplies = ArrayDeque<CompletableDeferred<ChatResult>>()
    var feedbackError: Exception? = null
    val feedbackCalls = mutableListOf<Pair<Long, String>>()

    override suspend fun config() = AppConfig(honeycombTraceUrl = "https://ui.honeycomb.io/t/{trace_id}")
    override suspend fun conversations() = conversations.keys.map { ConversationSummary(it, "Title $it", "", conversations[it]!!.size) }
    override suspend fun conversation(id: String) = Conversation(id, "CUS-0001", conversations[id]?.toList() ?: throw ApiError(404, "not_found", "No such conversation"))
    override suspend fun chat(conversationId: String?, message: String, chip: Boolean): ChatResult {
        chatCalls += Triple(conversationId, message, chip)
        return chatReplies.removeFirst().await()
    }
    override suspend fun feedback(messageId: Long, rating: String) {
        feedbackCalls += messageId to rating
        feedbackError?.let { throw it }
    }

    /** Stores the turn on the server as concierge-api does and returns what api.chat returns. */
    fun answer(conversationId: String, userText: String, reply: Message, span: SpanContext? = null, spanEnd: Long = 0): ChatResult {
        val list = conversations.getOrPut(conversationId) { mutableListOf() }
        list += msg(reply.id - 1, "user", userText)
        list += reply
        return ChatResult(ChatResponse(conversationId, reply), span, spanEnd)
    }
}

private class Recorded(val conversationId: String, val rating: String, val tappedAt: Long, val span: SpanContext?, val spanEnd: Long?)

@OptIn(ExperimentalCoroutinesApi::class)
class ChatViewModelTest {
    private val backend = FakeBackend()
    private val recorded = mutableListOf<Recorded>()
    private var now = 1_000_000L

    private fun TestScope.vm(conversationId: String? = null) =
        ChatViewModel(
            backend,
            conversationId,
            recorder = { c, r, t, s, e -> recorded += Recorded(c, r, t, s, e) },
            clock = { now },
            scope = backgroundScope,
        ).also { runCurrent() }

    @Test
    fun liveConfirmIsTheNewestConfirmWithNoUserMessageAfterIt() {
        // An assistant message without a confirm after the confirm keeps it live.
        assertEquals(2L, liveConfirmId(listOf(msg(1, "user"), msg(2, "assistant", "", CONFIRM), msg(3, "assistant", "Anything else?"))))
        // A support message does not answer it either.
        assertEquals(2L, liveConfirmId(listOf(msg(2, "assistant", "", CONFIRM), msg(3, "support", "Hi"))))
        // Only the newest of two confirm cards.
        assertEquals(4L, liveConfirmId(listOf(msg(2, "assistant", "", CONFIRM), msg(3, "user", "Change trade TRD-1 to 5"), msg(4, "assistant", "", CONFIRM))))
        // Answered.
        assertNull(liveConfirmId(listOf(msg(2, "assistant", "", CONFIRM), msg(3, "user", "Confirm"), msg(4, "assistant", "Done"))))
        assertNull(liveConfirmId(emptyList()))
    }

    @Test
    fun aMessageInFlightAnswersTheConfirmCard() = runTest {
        backend.conversations["c1"] = mutableListOf(msg(1, "user", "Transfer"), msg(2, "assistant", "", CONFIRM))
        val vm = vm("c1")
        assertEquals(2L, vm.state.value.liveConfirmId)
        backend.chatReplies += CompletableDeferred()
        vm.send("Confirm", chip = true)
        assertNull(vm.state.value.liveConfirmId)
    }

    @Test
    fun aLateAnswerForAConversationTheUserLeftIsDropped() = runTest {
        backend.conversations["c1"] = mutableListOf(msg(1, "user", "Hi"), msg(2, "assistant", "Hello"))
        backend.conversations["c2"] = mutableListOf(msg(10, "user", "Other"), msg(11, "assistant", "Other answer"))
        val reply = CompletableDeferred<ChatResult>()
        backend.chatReplies += reply
        val vm = vm("c1")
        vm.send("Show my portfolio", chip = true)
        runCurrent()
        vm.open("c2")
        runCurrent()
        reply.complete(backend.answer("c1", "Show my portfolio", msg(4, "assistant", "Your portfolio")))
        runCurrent()
        val s = vm.state.value
        assertEquals("c2", s.conversationId)
        assertEquals(listOf(10L, 11L), s.messages.map { it.id })
        assertNull(s.pendingUser)
        assertEquals(Phase.Idle, s.phase)
    }

    @Test
    fun aFailedSendShowsTheErrorAndTryAgainResendsItAsSent() = runTest {
        val vm = vm()
        val first = CompletableDeferred<ChatResult>()
        backend.chatReplies += first
        vm.setDraft("  what is my balance? ")
        vm.send(vm.state.value.draft, chip = false)
        assertEquals("", vm.state.value.draft)
        assertTrue(vm.state.value.phase is Phase.Waiting)
        // A second send while waiting does nothing.
        vm.send("Show my portfolio", chip = true)
        runCurrent()
        first.completeExceptionally(ApiError(502, "error", "502 Bad Gateway"))
        runCurrent()
        assertEquals(Phase.Failed("502 Bad Gateway"), vm.state.value.phase)
        assertEquals(PendingUser("what is my balance?", chip = false), vm.state.value.pendingUser)

        backend.chatReplies += CompletableDeferred(backend.answer("new-1", "what is my balance?", msg(2, "assistant", "You have $8,421.16")))
        vm.retry()
        runCurrent()
        assertEquals(
            listOf(Triple<String?, String, Boolean>(null, "what is my balance?", false), Triple(null, "what is my balance?", false)),
            backend.chatCalls,
        )
        val s = vm.state.value
        assertEquals(Phase.Idle, s.phase)
        assertNull(s.pendingUser)
        assertEquals("new-1", s.conversationId)
        assertEquals(listOf("user", "assistant"), s.messages.map { it.role })
        // The new conversation shows up in the list.
        assertEquals(listOf("new-1"), s.conversations?.map { it.id })
    }

    @Test
    fun feedbackRollsBackWhenTheServerRefusesIt() = runTest {
        backend.conversations["c1"] = mutableListOf(msg(1, "user", "Hi"), msg(2, "assistant", "Hello", feedback = "up"))
        val vm = vm("c1")
        backend.feedbackError = ApiError(0, "network", "Could not reach the server.")
        vm.rate(2, "down")
        assertEquals("down", vm.state.value.messages[1].feedback)
        runCurrent()
        assertEquals("up", vm.state.value.messages[1].feedback)
        assertTrue(recorded.isEmpty())
    }

    @Test
    fun feedbackOnAnAnswerFetchedHereIsTiedToItsClientSpan() = runTest {
        val span = SpanContext.create("0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331", TraceFlags.getSampled(), TraceState.getDefault())
        backend.conversations["c1"] = mutableListOf(msg(1, "user", "Hi"), msg(2, "assistant", "Hello"))
        backend.chatReplies += CompletableDeferred(backend.answer("c1", "Show my portfolio", msg(4, "assistant", "Portfolio"), span, spanEnd = 777L))
        val vm = vm("c1")
        vm.send("Show my portfolio", chip = true)
        runCurrent()
        now = 2_000_000L
        vm.rate(4, "up")
        vm.rate(2, "down") // from history: no span
        runCurrent()
        assertEquals(listOf(4L to "up", 2L to "down"), backend.feedbackCalls)
        val (here, old) = recorded
        assertEquals("c1", here.conversationId)
        assertEquals(span, here.span)
        assertEquals(777L, here.spanEnd)
        assertEquals(2_000_000L * 1_000_000, here.tappedAt)
        assertNull(old.span)
        assertEquals("down", old.rating)
    }

    @Test
    fun theFeedbackRecordMatchesTheSimulator() {
        val a = UserFeedback.attributes("c1", "down", 123L)
        assertEquals("user_feedback", a.get(UserFeedback.EVALUATION_NAME))
        assertEquals("down", a.get(UserFeedback.SCORE_LABEL))
        assertEquals(0L, a.get(UserFeedback.SCORE_VALUE))
        assertEquals("c1", a.get(UserFeedback.CONVERSATION_ID))
        assertEquals(123L, a.get(UserFeedback.TAPPED_AT))
        assertEquals(1L, UserFeedback.attributes("c1", "up", 1L).get(UserFeedback.SCORE_VALUE))
        assertNull(a.get(AttributeKey.stringKey("gen_ai.operation.name")))
    }

    @Test
    fun aPollPicksUpSupportRepliesButNotWhileWaiting() = runTest {
        backend.conversations["c1"] = mutableListOf(msg(1, "user", "Hi"), msg(2, "assistant", "Hello"))
        val vm = vm("c1")
        backend.conversations["c1"]!! += msg(3, "support", "I can help", )
        vm.pollOnce()
        assertEquals(listOf(1L, 2L, 3L), vm.state.value.messages.map { it.id })

        backend.chatReplies += CompletableDeferred()
        vm.send("Thanks", chip = false)
        backend.conversations["c1"]!! += msg(5, "support", "Anything else?")
        vm.pollOnce()
        assertEquals(listOf(1L, 2L, 3L), vm.state.value.messages.map { it.id })
    }

    @Test
    fun aTradeRowFillsTheComposer() = runTest {
        val vm = vm()
        vm.fill("Change trade TRD-00001234 to")
        assertEquals("Change trade TRD-00001234 to ", vm.state.value.draft)
        assertEquals(1, vm.state.value.focusRequest)
    }

    @Test
    fun transferFormMessages() {
        assertEquals("Add $250.00 to my account.", transferMessage(withdraw = false, amount = 250.0))
        assertEquals("Withdraw $1234.50 from my account.", transferMessage(withdraw = true, amount = 1234.5))
    }
}
