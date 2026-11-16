package com.fakeco.securities.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.fakeco.securities.api.Role

// The web app's palette (demo-system/web/src/styles/app.css), light and dark by system setting.

private val Light = lightColorScheme(
    primary = Color(0xFF0B5FFF),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFE3ECFF),
    onPrimaryContainer = Color(0xFF16202F),
    background = Color(0xFFF4F6FA),
    onBackground = Color(0xFF16202F),
    surface = Color.White,
    onSurface = Color(0xFF16202F),
    onSurfaceVariant = Color(0xFF566176),
    outline = Color(0xFFD9DFEB),
    error = Color(0xFFB3261E),
    errorContainer = Color(0xFFFDE4E1),
)

private val Dark = darkColorScheme(
    primary = Color(0xFF5B92FF),
    onPrimary = Color(0xFF08122A),
    primaryContainer = Color(0xFF1B2B4D),
    onPrimaryContainer = Color(0xFFE8EDF5),
    background = Color(0xFF0E131B),
    onBackground = Color(0xFFE8EDF5),
    surface = Color(0xFF171E29),
    onSurface = Color(0xFFE8EDF5),
    onSurfaceVariant = Color(0xFFA0ABBD),
    outline = Color(0xFF2E394C),
    error = Color(0xFFFF8B82),
    errorContainer = Color(0xFF421A18),
)

@Composable
fun FakeCoTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) Dark else Light, content = content)
}

/** Avatar and badge color of a role (--role-* in app.css). */
@Composable
fun roleColor(role: Role): Color {
    val dark = isSystemInDarkTheme()
    return when (role) {
        Role.CUSTOMER -> if (dark) Color(0xFF7AA5FF) else Color(0xFF0B5FFF)
        Role.SUPPORT -> if (dark) Color(0xFF5FD68D) else Color(0xFF0F7A3D)
        Role.OPERATIONS -> if (dark) Color(0xFFF1A85A) else Color(0xFFB45309)
        Role.COMPLIANCE -> if (dark) Color(0xFFC79AF0) else Color(0xFF7E3FBF)
    }
}

/** Donut and legend color of an asset class (--c-* in app.css). */
@Composable
fun assetColor(assetClass: String): Color {
    val dark = isSystemInDarkTheme()
    return when (assetClass) {
        "Stocks" -> if (dark) Color(0xFF6B9BFF) else Color(0xFF2F6BFF)
        "Bonds" -> if (dark) Color(0xFF3CC9B8) else Color(0xFF12A594)
        "Cash" -> if (dark) Color(0xFF9AA5B8) else Color(0xFF8B95A7)
        "Real Estate" -> if (dark) Color(0xFFF0A444) else Color(0xFFE08A1E)
        "Commodities" -> if (dark) Color(0xFFCF84EA) else Color(0xFFB04AD6)
        else -> Color.Gray
    }
}

/** Same labels as the web app (components/Layout.tsx). */
val ROLE_LABEL: Map<Role, String> = mapOf(
    Role.CUSTOMER to "Account holder",
    Role.SUPPORT to "Support",
    Role.OPERATIONS to "Operations",
    Role.COMPLIANCE to "Compliance",
)
