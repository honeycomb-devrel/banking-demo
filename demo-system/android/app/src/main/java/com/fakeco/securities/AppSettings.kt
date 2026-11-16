package com.fakeco.securities

import android.content.Context
import androidx.core.content.edit

/**
 * Where the app sends API calls and telemetry. Defaults come from gradle.properties
 * (fakecoServerUrl, fakecoOtlpUrl); the sign-in screen can change them at run time.
 *
 * - [serverUrl]: the web pod, for example http://10.0.2.2:30080. API calls go to <serverUrl>/api/...
 * - [otlpUrl]: the OTLP/HTTP base; the exporters add /v1/traces and /v1/logs. Without an override it
 *   is <serverUrl>/otlp, which the web pod's nginx forwards to otel-collector:4318.
 *
 * The API client reads [serverUrl] on every call. Telemetry reads [otlpUrl] once at process start,
 * so a changed OTLP endpoint applies after the app restarts.
 */
class AppSettings(context: Context) {
    private val prefs = context.getSharedPreferences("fakeco.settings", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = clean(prefs.getString(KEY_SERVER, null)).ifEmpty { clean(BuildConfig.DEFAULT_SERVER_URL) }
        set(value) = prefs.edit { putString(KEY_SERVER, clean(value)) }

    /** Empty means "<serverUrl>/otlp". */
    var otlpOverride: String
        get() = clean(prefs.getString(KEY_OTLP, null) ?: BuildConfig.DEFAULT_OTLP_URL)
        set(value) = prefs.edit { putString(KEY_OTLP, clean(value)) }

    val otlpUrl: String
        get() = otlpOverride.ifEmpty { "$serverUrl/otlp" }

    private fun clean(url: String?) = url.orEmpty().trim().trimEnd('/')

    private companion object {
        const val KEY_SERVER = "server_url"
        const val KEY_OTLP = "otlp_url"
    }
}
