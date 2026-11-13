package com.fakeco.securities

import android.app.Application
import com.fakeco.securities.api.ApiClient
import com.fakeco.securities.api.SessionStore
import com.fakeco.securities.telemetry.Telemetry

/** Starts telemetry first, then builds the shared objects the screens use. */
class FakeCoApp : Application() {
    lateinit var settings: AppSettings
        private set
    lateinit var session: SessionStore
        private set
    lateinit var api: ApiClient
        private set

    override fun onCreate() {
        super.onCreate()
        settings = AppSettings(this)
        session = SessionStore(this)
        // Before the API client: OkHttp clients pick up the instrumentation when they are built.
        Telemetry.start(this, settings.otlpUrl) { session.person.value }
        api = ApiClient(settings, session, BuildConfig.VERSION_NAME)
    }
}
