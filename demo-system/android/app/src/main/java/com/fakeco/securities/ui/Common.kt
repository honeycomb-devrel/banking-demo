// Small pieces every screen uses: formatting, loading state, error box and the top bar.
package com.fakeco.securities.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fakeco.securities.api.Person
import kotlinx.coroutines.delay
import java.text.NumberFormat
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** How often lists refresh, as in the web app (hooks.ts POLL). */
const val POLL_MS = 5_000L

fun usd(n: Double?): String = if (n == null) "–" else NumberFormat.getCurrencyInstance(Locale.US).format(n)

fun num(n: Double): String = NumberFormat.getNumberInstance(Locale.US).format(n)

/** "just now", "5 min ago", "3 h ago" or "Nov 12 4:05 PM", like format.ts when(). */
fun whenText(iso: String?): String {
    if (iso.isNullOrEmpty()) return "–"
    val t = runCatching { Instant.parse(iso) }.getOrNull() ?: return iso
    val s = Duration.between(t, Instant.now()).seconds
    return when {
        s < 60 -> "just now"
        s < 3600 -> "${s / 60} min ago"
        s < 86400 -> "${s / 3600} h ago"
        else -> DateTimeFormatter.ofPattern("MMM d h:mm a", Locale.US).withZone(ZoneId.systemDefault()).format(t)
    }
}

/** The state of one API load. */
data class Load<T>(val data: T? = null, val error: String? = null, val loading: Boolean = true)

class LoadHandle<T>(val state: MutableState<Load<T>>, private val counter: MutableState<Int>) {
    val value: Load<T> get() = state.value

    /** Load again now. */
    fun reload() {
        counter.value++
    }
}

/**
 * Loads [fetch] when the screen opens and when a key changes, and again every [pollMs] when set.
 * Keeps the last data while a reload runs or fails, like the web app's useApi.
 */
@Composable
fun <T> rememberLoad(vararg keys: Any?, pollMs: Long? = null, fetch: suspend () -> T): LoadHandle<T> {
    val state = remember(*keys) { mutableStateOf(Load<T>()) }
    val counter = remember(*keys) { mutableStateOf(0) }
    val tick by counter
    LaunchedEffect(*keys, tick) {
        while (true) {
            state.value = state.value.copy(loading = true)
            state.value = try {
                Load(fetch(), null, false)
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                state.value.copy(error = e.message ?: e.toString(), loading = false)
            }
            if (pollMs == null) break
            delay(pollMs)
        }
    }
    return LoadHandle(state, counter)
}

@Composable
fun ErrorBox(message: String?, modifier: Modifier = Modifier) {
    if (message == null) return
    Text(
        message,
        color = MaterialTheme.colorScheme.error,
        modifier = modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.errorContainer, RoundedCornerShape(8.dp))
            .padding(12.dp),
    )
}

@Composable
fun Loading(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
        CircularProgressIndicator()
    }
}

/** Initials in a circle of the role's color. */
@Composable
fun Avatar(person: Person, size: Int = 40) {
    val initials = person.name.split(" ").filter { it.isNotEmpty() }.take(2).joinToString("") { it.first().uppercase() }
    Box(
        Modifier.size(size.dp).background(roleColor(person.role), CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        Text(initials, color = Color.White, fontWeight = FontWeight.Bold, fontSize = (size * 0.38).sp)
    }
}

/** Top bar with the signed-in person and "Switch person", as in the web header. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppTopBar(title: String, person: Person?, onSwitchPerson: () -> Unit, navigationIcon: @Composable () -> Unit = {}) {
    TopAppBar(
        title = {
            Column {
                Text(title, fontWeight = FontWeight.SemiBold)
                if (person != null) {
                    Text(
                        "${person.name} · ${ROLE_LABEL[person.role]} · ${person.id}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        },
        navigationIcon = navigationIcon,
        actions = { TextButton(onClick = onSwitchPerson) { Text("Switch person") } },
    )
}
