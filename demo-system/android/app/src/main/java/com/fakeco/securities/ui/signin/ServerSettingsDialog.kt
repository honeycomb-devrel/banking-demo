package com.fakeco.securities.ui.signin

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties

/**
 * Edits the server and the OTLP override (AppSettings) and shows what telemetry uses now.
 *
 * @param serverUrl, otlpOverride the saved values the fields start from
 * @param defaultServerUrl what an empty server field means (the build default)
 * @param activeOtlpUrl the OTLP base telemetry was started with (Telemetry.otlpUrl)
 * @param sessionId the telemetry session (Telemetry.sessionId); empty when telemetry is off
 * @param onSave gets the trimmed fields; only called when both are empty or valid URLs
 */
@Composable
fun ServerSettingsDialog(
    serverUrl: String,
    otlpOverride: String,
    defaultServerUrl: String,
    activeOtlpUrl: String,
    sessionId: String,
    onSave: (server: String, otlpOverride: String) -> Unit,
    onDismiss: () -> Unit,
) {
    var server by rememberSaveable { mutableStateOf(serverUrl) }
    var otlp by rememberSaveable { mutableStateOf(otlpOverride) }
    val serverProblem = urlProblem(server)
    val otlpProblem = urlProblem(otlp)
    val nextOtlp = effectiveOtlpUrl(server, otlp, defaultServerUrl)
    val restartNeeded = serverProblem == null && otlpProblem == null && nextOtlp != activeOtlpUrl

    // A plain Dialog sized by its content, not AlertDialog: AlertDialog with these fields never
    // settled in the Robolectric screenshot test at phone width (Compose stayed busy).
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(
            shape = RoundedCornerShape(24.dp),
            color = MaterialTheme.colorScheme.surface,
            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
            modifier = Modifier.padding(20.dp).widthIn(max = 560.dp).fillMaxWidth(),
        ) {
            Column(Modifier.padding(24.dp)) {
                Text("Server settings", style = MaterialTheme.typography.headlineSmall)
                Column(
                    Modifier.weight(1f, fill = false).padding(top = 16.dp).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    OutlinedTextField(
                        value = server,
                        onValueChange = { server = it },
                        label = { Text("Server") },
                        placeholder = { Text(defaultServerUrl) },
                        supportingText = { Text(serverProblem ?: "API calls go to <server>/api. Empty means $defaultServerUrl.") },
                        isError = serverProblem != null,
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = otlp,
                        onValueChange = { otlp = it },
                        label = { Text("OTLP endpoint") },
                        placeholder = { Text("<server>/otlp") },
                        supportingText = { Text(otlpProblem ?: "Empty means ${effectiveOtlpUrl(server, "", defaultServerUrl)}. The app posts to /v1/traces, /v1/logs and /v1/metrics under it.") },
                        isError = otlpProblem != null,
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Text("Telemetry now", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
                    SelectionContainer {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text("OTLP endpoint: ${activeOtlpUrl.ifEmpty { "not started" }}", style = MaterialTheme.typography.bodySmall)
                            Text("Session: ${sessionId.ifEmpty { "telemetry is off" }}", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Text(
                        if (restartNeeded) {
                            "Telemetry keeps sending to $activeOtlpUrl until the app restarts; after that it sends to $nextOtlp."
                        } else {
                            "A changed OTLP endpoint applies after the app restarts. A changed server applies at once."
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = if (restartNeeded) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Row(Modifier.align(Alignment.End).padding(top = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = onDismiss) { Text("Cancel") }
                    TextButton(onClick = { onSave(server.trim(), otlp.trim()) }, enabled = serverProblem == null && otlpProblem == null) {
                        Text("Save")
                    }
                }
            }
        }
    }
}
