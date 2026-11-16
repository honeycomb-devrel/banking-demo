package com.fakeco.securities.ui.signin

import android.app.Application
import androidx.compose.runtime.Composable
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Personas
import com.fakeco.securities.api.Role
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.Load
import com.github.takahirom.roborazzi.ExperimentalRoborazziApi
import com.github.takahirom.roborazzi.captureRoboImage
import com.github.takahirom.roborazzi.captureScreenRoboImage
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** The sign-in screen and the server settings, light and dark: app/build/outputs/roborazzi/SignIn_*.png */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi", application = Application::class)
class SignInScreenshotTest {
    @get:Rule val compose = createComposeRule()

    private val personas = Personas(
        customers = (1..60).map { n ->
            val first = listOf("Dana", "Marcus", "Priya", "Jordan", "Elena", "Tomás", "Aisha", "Wei")[n % 8]
            val last = listOf("Ruiz", "Okafor", "Shah", "Lindqvist", "Moreau", "Park", "Hassan")[n % 7]
            val id = "CUS-%04d".format(n)
            Person(id, Role.CUSTOMER, "$first $last", "${first.lowercase()}.${last.lowercase()}@example.com", if (n >= 58) "Whale: ${100 + n} holdings" else "${5 + n % 14} holdings")
        },
        staff = listOf(
            Person("CMP-lee", Role.COMPLIANCE, "Lee Tran", note = "Compliance"),
            Person("OPS-kai", Role.OPERATIONS, "Kai Jensen", note = "Operations"),
            Person("OPS-mia", Role.OPERATIONS, "Mia Rossi", note = "Operations"),
            Person("SUP-ava", Role.SUPPORT, "Ava Chen", note = "Support"),
            Person("SUP-ben", Role.SUPPORT, "Ben Ortiz", note = "Support"),
        ),
    )
    private val ben = personas.staff.last()

    private fun screen(
        load: Load<Personas> = Load(personas, null, false),
        query: String = "",
        current: Person? = ben,
        busyId: String? = null,
        signInError: String? = null,
    ): @Composable () -> Unit = {
        FakeCoTheme {
            SignInScreen(load, query, {}, current, busyId, signInError, "http://10.0.2.2:30080", {}, {}, {})
        }
    }

    private fun shot(name: String, dark: Boolean, content: @Composable () -> Unit) {
        RuntimeEnvironment.setQualifiers(if (dark) "+night" else "+notnight")
        captureRoboImage("build/outputs/roborazzi/SignIn_${name}_${if (dark) "dark" else "light"}.png", content = content)
    }

    @Test fun loadedLight() = shot("loaded", false, screen())

    @Test fun loadedDark() = shot("loaded", true, screen())

    @Test fun searchWhaleLight() = shot("search_whale", false, screen(query = "whale"))

    @Test fun noMatchLight() = shot("no_match", false, screen(query = "zebra"))

    @Test fun noMatchDark() = shot("no_match", true, screen(query = "zebra"))

    @Test fun loadErrorLight() = shot("load_error", false, screen(load = Load(null, "Could not reach the server.", false), current = null))

    @Test fun loadErrorDark() = shot("load_error", true, screen(load = Load(null, "Could not reach the server.", false), current = null))

    @Test fun signingInLight() = shot(
        "signing_in",
        false,
        screen(busyId = "OPS-kai", signInError = null),
    )

    @Test fun signInFailedDark() = shot("sign_in_failed", true, screen(signInError = "Could not sign in as Kai Jensen: Could not reach the server."))

    @OptIn(ExperimentalRoborazziApi::class)
    /** The dialog is its own window, so this captures the screen; dark comes from @Config on the test. */
    private fun settings(dark: Boolean, otlpOverride: String) {
        compose.setContent {
            FakeCoTheme {
                ServerSettingsDialog(
                    serverUrl = "http://10.0.2.2:30080",
                    otlpOverride = otlpOverride,
                    defaultServerUrl = "http://10.0.2.2:30080",
                    activeOtlpUrl = "http://10.0.2.2:30080/otlp",
                    sessionId = "8f2c41d09a7be5f3c6d1e0a9b4f7c2d1",
                    onSave = { _, _ -> },
                    onDismiss = {},
                )
            }
        }
        val variant = if (otlpOverride.isEmpty()) "" else "_changed"
        captureScreenRoboImage("build/outputs/roborazzi/SignIn_settings${variant}_${if (dark) "dark" else "light"}.png")
    }

    @Test fun settingsLight() = settings(false, "")

    @Config(qualifiers = "+night")
    @Test fun settingsDark() = settings(true, "")

    @Test fun settingsChangedOtlpLight() = settings(false, "http://192.168.1.20:4318")
}
