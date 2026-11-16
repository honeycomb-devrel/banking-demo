package com.fakeco.securities.ui.chat

import com.fakeco.securities.telemetry.Telemetry
import io.opentelemetry.api.common.AttributeKey
import io.opentelemetry.api.common.Attributes
import io.opentelemetry.api.trace.SpanContext

/**
 * The thumbs up or down record, as the simulator writes it (concierge/conversation.py, "feedback
 * tap"): a gen_ai.evaluation.result event in the trace of the rated answer, stamped at the end of
 * the client span that fetched it, with the real tap time in app.feedback.tapped_at_unix_nano.
 * Evaluation records never set gen_ai.operation.name (SPEC section 4).
 */
object UserFeedback {
    const val EVENT_NAME = "gen_ai.evaluation.result"

    val CONVERSATION_ID: AttributeKey<String> = AttributeKey.stringKey("gen_ai.conversation.id")
    val EVALUATION_NAME: AttributeKey<String> = AttributeKey.stringKey("gen_ai.evaluation.name")
    val SCORE_LABEL: AttributeKey<String> = AttributeKey.stringKey("gen_ai.evaluation.score.label")
    val SCORE_VALUE: AttributeKey<Long> = AttributeKey.longKey("gen_ai.evaluation.score.value")
    val TAPPED_AT: AttributeKey<Long> = AttributeKey.longKey("app.feedback.tapped_at_unix_nano")

    fun attributes(conversationId: String, rating: String, tappedAtNanos: Long): Attributes =
        Attributes.builder()
            .put(CONVERSATION_ID, conversationId)
            .put(EVALUATION_NAME, "user_feedback")
            .put(SCORE_LABEL, rating)
            .put(SCORE_VALUE, if (rating == "up") 1L else 0L)
            .put(TAPPED_AT, tappedAtNanos)
            .build()

    /** Without a span (the answer came from history) the record is stamped now, outside any trace. */
    fun record(conversationId: String, rating: String, tappedAtNanos: Long, span: SpanContext?, spanEndNanos: Long?) {
        Telemetry.event(
            EVENT_NAME,
            attributes(conversationId, rating, tappedAtNanos),
            span = span,
            epochNanos = if (span != null) spanEndNanos else null,
        )
    }
}
