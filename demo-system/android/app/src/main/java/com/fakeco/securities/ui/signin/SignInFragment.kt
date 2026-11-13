package com.fakeco.securities.ui.signin

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.fragment.app.Fragment
import androidx.fragment.compose.content
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.fakeco.securities.BuildConfig
import com.fakeco.securities.telemetry.Telemetry
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.app
import com.fakeco.securities.ui.navigator
import com.fakeco.securities.ui.rememberLoad
import kotlinx.coroutines.launch

/** Persona sign-in: pick a person, get a token, go to their home screen. Also the server settings. */
class SignInFragment : Fragment() {
    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View = content {
        val scope = rememberCoroutineScope()
        val current by app.session.person.collectAsStateWithLifecycle()
        var serverUrl by remember { mutableStateOf(app.settings.serverUrl) }
        // A new server starts a fresh load (no stale list from the old one).
        val personas = rememberLoad(serverUrl) { app.api.personas() }
        var query by rememberSaveable { mutableStateOf("") }
        var busyId by remember { mutableStateOf<String?>(null) }
        var signInError by remember { mutableStateOf<String?>(null) }
        var showSettings by rememberSaveable { mutableStateOf(false) }

        FakeCoTheme {
            SignInScreen(
                personas = personas.value,
                query = query,
                onQueryChange = { query = it },
                current = current,
                busyId = busyId,
                signInError = signInError,
                serverUrl = serverUrl,
                onPick = { p ->
                    busyId = p.id
                    signInError = null
                    scope.launch {
                        try {
                            navigator.showHome(signIn(app.api, app.session, p.id))
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            signInError = "Could not sign in as ${p.name}: ${e.message ?: e.toString()}"
                            busyId = null
                        }
                    }
                },
                onRetry = personas::reload,
                onOpenSettings = { showSettings = true },
            )
            if (showSettings) {
                ServerSettingsDialog(
                    serverUrl = app.settings.serverUrl,
                    otlpOverride = app.settings.otlpOverride,
                    defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
                    activeOtlpUrl = Telemetry.otlpUrl,
                    sessionId = Telemetry.sessionId,
                    onSave = { server, otlp ->
                        app.settings.serverUrl = server
                        app.settings.otlpOverride = otlp
                        showSettings = false
                        signInError = null
                        if (app.settings.serverUrl == serverUrl) personas.reload() else serverUrl = app.settings.serverUrl
                    },
                    onDismiss = { showSettings = false },
                )
            }
        }
    }
}
