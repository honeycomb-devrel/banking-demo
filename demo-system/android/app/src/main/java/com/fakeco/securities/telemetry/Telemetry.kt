// OpenTelemetry for the Android app: the opentelemetry-android agent, OTLP/HTTP to the demo
// collector, and the same persona attributes as the web app (demo-system/SPEC.md section 4).
// README.md in demo-system/android lists what is sent; keep it and this file in step, and use
// the same names on iOS.
//
// Everything here fails quietly: without a collector the app works the same.
package com.fakeco.securities.telemetry

import android.app.Application
import android.util.Log
import com.fakeco.securities.BuildConfig
import com.fakeco.securities.api.ChatCallTag
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Role
import io.opentelemetry.android.Incubating
import io.opentelemetry.android.OpenTelemetryRum
import io.opentelemetry.android.agent.OpenTelemetryRumInitializer
import io.opentelemetry.api.common.AttributeKey
import io.opentelemetry.api.common.Attributes
import io.opentelemetry.api.common.AttributesBuilder
import io.opentelemetry.api.logs.Logger
import io.opentelemetry.api.logs.Severity
import io.opentelemetry.api.trace.Span
import io.opentelemetry.api.trace.SpanContext
import io.opentelemetry.context.Context
import io.opentelemetry.instrumentation.api.instrumenter.AttributesExtractor
import io.opentelemetry.instrumentation.library.okhttp.OkHttpInstrumentation
import okhttp3.Interceptor
import okhttp3.Response
import java.util.concurrent.TimeUnit
import kotlin.time.Duration.Companion.milliseconds

object Telemetry {
    const val SERVICE_NAME = "concierge-android"
    const val SERVICE_NAMESPACE = "fakeco-securities"
    private const val SCOPE = "com.fakeco.securities"
    private const val TAG = "fakeco.otel"

    val SESSION_ID: AttributeKey<String> = AttributeKey.stringKey("session.id")
    val PERSONA_ROLE: AttributeKey<String> = AttributeKey.stringKey("app.persona.role")
    val CUSTOMER_ID: AttributeKey<String> = AttributeKey.stringKey("app.customer.id")
    val CUSTOMER_NAME: AttributeKey<String> = AttributeKey.stringKey("app.customer.name")
    val STAFF_ID: AttributeKey<String> = AttributeKey.stringKey("app.staff.id")
    val CHAT_CHIP: AttributeKey<Boolean> = AttributeKey.booleanKey("app.chat.chip")

    @Volatile
    var rum: OpenTelemetryRum? = null
        private set

    /** Who is signed in now; read on every span and log record. */
    @Volatile
    private var persona: () -> Person? = { null }

    /** The OTLP base URL telemetry was started with ("" before [start]). */
    @Volatile
    var otlpUrl: String = ""
        private set

    /**
     * Starts the agent. Call once from Application.onCreate, before any OkHttpClient is built:
     * the OkHttp instrumentation reads its configuration when a client is built.
     *
     * @param otlpUrl OTLP/HTTP base URL; the exporters add /v1/traces, /v1/logs and /v1/metrics.
     * @param currentPersona the signed-in person, or null; read on every span and log record.
     */
    @OptIn(Incubating::class)
    fun start(app: Application, otlpUrl: String, currentPersona: () -> Person?) {
        if (rum != null) return
        persona = currentPersona
        this.otlpUrl = otlpUrl
        try {
            val started = OpenTelemetryRumInitializer.initialize(app) {
                httpExport {
                    baseUrl = otlpUrl
                }
                resource {
                    put("service.name", SERVICE_NAME)
                    put("service.version", BuildConfig.VERSION_NAME)
                    put("service.namespace", SERVICE_NAMESPACE)
                    put("deployment.environment.name", "demo")
                }
                // Read on every span and log record, so sign-in and sign-out apply at once.
                // session.id comes from the agent's session manager.
                globalAttributesSupplier { { personaAttributes() } }
                instrumentations {
                    // Frozen frames (>700 ms) and slow frames (>16 ms) are counted per screen.
                    slowRenderingReporter { detectionPollInterval(1000.milliseconds) }
                }
            }
            // The agent installs the OkHttp instrumentation found on the classpath with default
            // settings. Installing a configured instance replaces it; OkHttpClient.Builder.build()
            // reads it, so this must run before the API client is built.
            OkHttpInstrumentation().apply {
                addAttributesExtractor(ChatAttributesExtractor)
                capturedResponseHeaders = listOf("content-type")
            }.install(app, started)
            rum = started
            Log.i(TAG, "OpenTelemetry started: OTLP $otlpUrl, session ${started.sessionProvider.getSessionId()}")
        } catch (e: Exception) {
            Log.w(TAG, "OpenTelemetry did not start; the app works without it", e)
        }
    }

    /** The session the agent is in now ("" before [start]). */
    val sessionId: String
        get() = rum?.sessionProvider?.getSessionId().orEmpty()

    /** The attributes that belong on every span and log record (besides session.id, which the agent adds). */
    fun personaAttributes(): Attributes {
        val p = persona() ?: return Attributes.empty()
        return Attributes.builder()
            .put(PERSONA_ROLE, p.role.json)
            .put(if (p.role == Role.CUSTOMER) CUSTOMER_ID else STAFF_ID, p.id)
            .apply { if (p.role == Role.CUSTOMER) put(CUSTOMER_NAME, p.name) }
            .build()
    }

    private val logger: Logger?
        get() = rum?.openTelemetry?.logsBridge?.get(SCOPE)

    /**
     * Emits an OpenTelemetry event (a log record with an event name), for example
     * `app.feedback`. [span] ties it to a trace; [epochNanos] stamps it at another time than now.
     */
    fun event(name: String, attributes: Attributes = Attributes.empty(), span: SpanContext? = null, epochNanos: Long? = null) {
        val l = logger ?: return
        try {
            l.logRecordBuilder()
                .setEventName(name)
                .setAllAttributes(attributes)
                .apply { if (span != null && span.isValid) setContext(Context.root().with(Span.wrap(span))) }
                .apply { if (epochNanos != null) setTimestamp(epochNanos, TimeUnit.NANOSECONDS) }
                .emit()
        } catch (e: Exception) {
            Log.w(TAG, "event $name not sent", e)
        }
    }

    /** Emits a plain log record, for example "chat reply complete". */
    fun log(
        severity: Severity,
        body: String,
        attributes: Attributes = Attributes.empty(),
        span: SpanContext? = null,
        epochNanos: Long? = null,
    ) {
        val l = logger ?: return
        try {
            l.logRecordBuilder()
                .setSeverity(severity)
                .setSeverityText(severity.name)
                .setBody(body)
                .setAllAttributes(attributes)
                .apply { if (span != null && span.isValid) setContext(Context.root().with(Span.wrap(span))) }
                .apply { if (epochNanos != null) setTimestamp(epochNanos, TimeUnit.NANOSECONDS) }
                .emit()
        } catch (e: Exception) {
            Log.w(TAG, "log record not sent", e)
        }
    }

    /**
     * Adds app.chat.chip to the client span of POST /api/chat, keeps the span for the caller
     * (ChatCallTag), and logs "chat message sent" and "chat reply complete" (or "chat request
     * failed: <error>") on it, as the real Concierge Android app does.
     */
    private object ChatAttributesExtractor : AttributesExtractor<Interceptor.Chain, Response> {
        override fun onStart(attributes: AttributesBuilder, parentContext: Context, request: Interceptor.Chain) {
            val tag = request.request().tag(ChatCallTag::class.java) ?: return
            attributes.put(CHAT_CHIP, tag.chip)
            tag.startEpochNanos = nowNanos()
        }

        override fun onEnd(
            attributes: AttributesBuilder,
            context: Context,
            request: Interceptor.Chain,
            response: Response?,
            error: Throwable?,
        ) {
            val tag = request.request().tag(ChatCallTag::class.java) ?: return
            val span = Span.fromContext(context).spanContext
            tag.spanContext = span
            tag.endEpochNanos = nowNanos()
            // Logged here, not at send time, because only now is the client span known.
            log(Severity.INFO, "chat message sent", span = span, epochNanos = tag.startEpochNanos.takeIf { it > 0 })
            if (error != null) {
                log(Severity.ERROR, "chat request failed: ${error.javaClass.simpleName}", span = span)
            } else if (response != null && !response.isSuccessful) {
                log(Severity.ERROR, "chat request failed: HTTP ${response.code}", span = span)
            } else {
                log(Severity.INFO, "chat reply complete", span = span)
            }
        }
    }

    fun nowNanos(): Long = TimeUnit.MILLISECONDS.toNanos(System.currentTimeMillis())
}
