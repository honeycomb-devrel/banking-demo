// Typed client for the public API (demo-system/SPEC.md section 3). Paths and fields are the
// ones in the spec. Every call goes through OkHttp, which the OpenTelemetry OkHttp
// instrumentation wraps (ByteBuddy, at build time): each call is a CLIENT span named after its
// method, and the request carries W3C traceparent, so the backend trace continues the app's.
package com.fakeco.securities.api

import com.fakeco.securities.AppSettings
import io.opentelemetry.api.trace.SpanContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

val ApiJson = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
    encodeDefaults = true
}

/** A failed call. [status] 0 means the server could not be reached. */
class ApiError(val status: Int, val code: String, message: String) : Exception(message)

/**
 * Attached to a chat request with Request.tag(). The telemetry extractor reads [chip] into
 * app.chat.chip and writes the client span it made into [spanContext], so feedback on the answer
 * can point at the span that fetched it.
 */
class ChatCallTag(val chip: Boolean) {
    @Volatile var spanContext: SpanContext? = null

    /** When the client span started (epoch nanoseconds), 0 if not yet. */
    @Volatile var startEpochNanos: Long = 0

    /** When the client span ended (epoch nanoseconds), 0 if not yet. */
    @Volatile var endEpochNanos: Long = 0
}

/** A chat answer with the client span that fetched it (null when telemetry is off). */
data class ChatResult(val response: ChatResponse, val clientSpan: SpanContext?, val clientSpanEndEpochNanos: Long)

class ApiClient(
    private val settings: AppSettings,
    private val session: SessionStore,
    private val appVersion: String,
) {
    /** Called when a call with a token comes back 401 (sign in again). */
    @Volatile var onUnauthorized: () -> Unit = {}

    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    // POST /api/chat can take minutes (a runaway valuation); concierge-api gives up after 300 s and nginx after 330 s.
    private val chatClient: OkHttpClient = client.newBuilder()
        .readTimeout(335, TimeUnit.SECONDS)
        .callTimeout(335, TimeUnit.SECONDS)
        .build()

    // 3.1 Session
    suspend fun config(): AppConfig = get("/config")
    suspend fun personas(): Personas = get("/personas")
    suspend fun login(userId: String): LoginResponse = post("/login", ApiJson.encodeToString(mapOf("user_id" to userId)))
    suspend fun me(): Person = get("/me")

    // 3.2 Customer
    suspend fun summary(): Summary = get("/summary")
    suspend fun trades(status: String = "all"): List<Trade> = get("/trades${qs("status" to status)}")
    suspend fun transfers(): List<Transfer> = get("/transfers")
    suspend fun notifications(): List<Notification> = get("/notifications")

    // 3.3 Chat
    suspend fun conversations(): List<ConversationSummary> = get("/conversations")
    suspend fun conversation(id: String): Conversation = get("/conversations/${enc(id)}")

    suspend fun chat(conversationId: String?, message: String, chip: Boolean): ChatResult {
        val tag = ChatCallTag(chip)
        val body = ApiJson.encodeToString(ChatRequest(conversationId, message, chip))
        val res: ChatResponse = call("POST", "/chat", body, chatClient, tag)
        return ChatResult(res, tag.spanContext, tag.endEpochNanos)
    }

    suspend fun feedback(messageId: Long, rating: String): OkResponse =
        post("/messages/$messageId/feedback", ApiJson.encodeToString(FeedbackRequest(rating)))

    // 3.4 Support
    suspend fun supportConversations(outcome: String? = null, feedback: String? = null, limit: Int = 50): List<ConversationRow> =
        get("/support/conversations${qs("outcome" to outcome, "feedback" to feedback, "limit" to limit.toString())}")

    // 3.5 Operations
    suspend fun opsServices(): List<Service> = get("/ops/services")
    suspend fun opsQueues(): List<Queue> = get("/ops/queues")

    // 3.6 Compliance
    suspend fun holds(): List<Hold> = get("/compliance/holds")

    private suspend inline fun <reified R> get(path: String): R = call("GET", path, null, client, null)

    private suspend inline fun <reified R> post(path: String, body: String): R = call("POST", path, body, client, null)

    private suspend inline fun <reified R> call(method: String, path: String, body: String?, http: OkHttpClient, tag: ChatCallTag?): R {
        val text = send(method, path, body, http, tag)
        return ApiJson.decodeFromString(text)
    }

    /** Sends one request and returns the response body, or throws [ApiError]. */
    private suspend fun send(method: String, path: String, body: String?, http: OkHttpClient, tag: ChatCallTag?): String =
        withContext(Dispatchers.IO) {
            val token = session.token
            val request = Request.Builder()
                .url("${settings.serverUrl}/api$path")
                .method(method, body?.toRequestBody(JSON))
                .header("Accept", "application/json")
                // The backend's app_hang_on_send fault looks at this (SPEC 3.5).
                .header("x-app-version", appVersion)
                .apply { if (token != null) header("Authorization", "Bearer $token") }
                .apply { if (tag != null) tag(ChatCallTag::class.java, tag) }
                .build()
            val response = try {
                http.newCall(request).execute()
            } catch (e: IOException) {
                throw ApiError(0, "network", "Could not reach the server.")
            } catch (e: IllegalArgumentException) {
                throw ApiError(0, "bad_url", "The server address is not a valid URL: ${settings.serverUrl}")
            }
            response.use {
                val text = it.body.string()
                if (!it.isSuccessful) {
                    val detail = runCatching { ApiJson.decodeFromString<ErrorBody>(text).error }.getOrNull()
                    if (it.code == 401 && token != null) onUnauthorized()
                    throw ApiError(it.code, detail?.code ?: "error", detail?.message?.ifEmpty { null } ?: "${it.code} ${it.message}".trim())
                }
                text
            }
        }

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8").replace("+", "%20")

    private fun qs(vararg params: Pair<String, String?>): String {
        val parts = params.filter { (_, v) -> !v.isNullOrEmpty() && v != "all" }.map { (k, v) -> "$k=${enc(v!!)}" }
        return if (parts.isEmpty()) "" else "?" + parts.joinToString("&")
    }

    private companion object {
        val JSON = "application/json".toMediaType()
    }
}
