import Foundation
import OpenTelemetryApi

/// The thumbs up or down record, as the simulator writes it (concierge/conversation.py, "feedback tap") and the Android
/// app sends it (ui/chat/UserFeedback.kt): a gen_ai.evaluation.result event in the trace of the rated answer, stamped
/// at the end of the client span that fetched it, with the real tap time in app.feedback.tapped_at_unix_nano.
/// Evaluation records never set gen_ai.operation.name (SPEC section 4).
enum UserFeedback {
    static let eventName = "gen_ai.evaluation.result"

    static func attributes(conversationId: String, rating: String, tappedAt: Date) -> [String: AttributeValue] {
        [
            "gen_ai.conversation.id": .string(conversationId),
            "gen_ai.evaluation.name": .string("user_feedback"),
            "gen_ai.evaluation.score.label": .string(rating),
            "gen_ai.evaluation.score.value": .int(rating == "up" ? 1 : 0),
            "app.feedback.tapped_at_unix_nano": .int(Int(tappedAt.timeIntervalSince1970 * 1_000_000_000)),
        ]
    }

    /// Call after POST /api/messages/{id}/feedback succeeded. Without a span (the answer came from history) the record
    /// is stamped now, outside any trace.
    static func record(conversationId: String, rating: String, tappedAt: Date, span: SpanContext?, spanEnd: Date?) {
        Telemetry.event(eventName, attributes: attributes(conversationId: conversationId, rating: rating, tappedAt: tappedAt),
                        span: span, timestamp: span != nil ? spanEnd : nil)
    }
}
