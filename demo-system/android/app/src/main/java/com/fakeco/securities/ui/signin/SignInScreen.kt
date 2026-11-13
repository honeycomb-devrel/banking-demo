// The persona picker, drawn from state passed in (SignInFragment holds the state), so tests render it.
// Matches demo-system/web/src/pages/SignIn.tsx.
package com.fakeco.securities.ui.signin

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.calculateEndPadding
import androidx.compose.foundation.layout.calculateStartPadding
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Personas
import com.fakeco.securities.ui.Avatar
import com.fakeco.securities.ui.ErrorBox
import com.fakeco.securities.ui.Load
import com.fakeco.securities.ui.Loading
import com.fakeco.securities.ui.ROLE_LABEL
import com.fakeco.securities.ui.roleColor

/**
 * @param personas the GET /api/personas load
 * @param current the signed-in person, marked in the list
 * @param busyId the person a sign-in is running for; while set, every card is disabled
 * @param signInError why the last sign-in failed
 * @param serverUrl shown with a load error, so a wrong address is easy to spot
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SignInScreen(
    personas: Load<Personas>,
    query: String,
    onQueryChange: (String) -> Unit,
    current: Person?,
    busyId: String?,
    signInError: String?,
    serverUrl: String,
    onPick: (Person) -> Unit,
    onRetry: () -> Unit,
    onOpenSettings: () -> Unit,
) {
    Scaffold(
        contentWindowInsets = WindowInsets.safeDrawing,
        topBar = {
            TopAppBar(
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        BrandMark()
                        Column(Modifier.padding(start = 10.dp)) {
                            Text("FakeCo Securities", fontWeight = FontWeight.SemiBold)
                            if (current != null) {
                                Text(
                                    "Signed in as ${current.name}",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    }
                },
                actions = { TextButton(onClick = onOpenSettings) { Text("Server settings") } },
            )
        },
    ) { inner ->
        val dir = LocalLayoutDirection.current
        LazyVerticalGrid(
            columns = GridCells.Adaptive(minSize = 280.dp),
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(
                start = inner.calculateStartPadding(dir) + 16.dp,
                end = inner.calculateEndPadding(dir) + 16.dp,
                top = inner.calculateTopPadding() + 8.dp,
                bottom = inner.calculateBottomPadding() + 24.dp,
            ),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            fullLine {
                Column(Modifier.padding(bottom = 6.dp)) {
                    Text("Who are you today?", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                    Text(
                        "Pick a person to sign in. There are no passwords; this is a demo.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = 4.dp),
                    )
                }
            }
            if (signInError != null) fullLine { ErrorBox(signInError) }
            val data = personas.data
            when {
                data != null -> {
                    if (personas.error != null) fullLine { ErrorBox("Could not refresh the list: ${personas.error}") }
                    personaSections(data, query, onQueryChange, current, busyId, onPick)
                }
                personas.error != null -> fullLine { LoadFailed(personas.error, serverUrl, personas.loading, onRetry, onOpenSettings) }
                else -> fullLine { Loading() }
            }
        }
    }
}

private const val SEARCH_LABEL = "Search by name, ID or email"

private fun LazyGridScope.fullLine(content: @Composable () -> Unit) {
    item(span = { GridItemSpan(maxLineSpan) }) { content() }
}

private fun LazyGridScope.personaSections(
    data: Personas,
    query: String,
    onQueryChange: (String) -> Unit,
    current: Person?,
    busyId: String?,
    onPick: (Person) -> Unit,
) {
    for ((role, people) in staffByRole(data.staff)) {
        fullLine { SectionTitle(ROLE_LABEL.getValue(role)) }
        items(people, key = { it.id }) { p -> PersonaCard(p, current?.id == p.id, busyId, onPick) }
    }
    val customers = filterCustomers(data.customers, query)
    fullLine { SectionTitle("Account holders", "${customers.size} of ${data.customers.size}") }
    fullLine {
        // A label above the field, as on the web, so the example placeholder shows while it is empty.
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(SEARCH_LABEL, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedTextField(
                value = query,
                onValueChange = onQueryChange,
                placeholder = { Text("Dana, CUS-0042, whale…") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                trailingIcon = if (query.isEmpty()) null else ({ TextButton(onClick = { onQueryChange("") }) { Text("Clear") } }),
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = SEARCH_LABEL },
            )
        }
    }
    items(customers, key = { it.id }) { p -> PersonaCard(p, current?.id == p.id, busyId, onPick) }
    if (customers.isEmpty()) {
        fullLine {
            Text(
                "Nobody matches “${query.trim()}”.",
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(vertical = 16.dp),
            )
        }
    }
}

@Composable
private fun BrandMark() {
    Box(
        Modifier.size(28.dp).background(MaterialTheme.colorScheme.primary, RoundedCornerShape(7.dp)),
        contentAlignment = Alignment.Center,
    ) {
        Text("F", color = MaterialTheme.colorScheme.onPrimary, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun SectionTitle(title: String, count: String? = null) {
    Row(Modifier.padding(top = 14.dp), verticalAlignment = Alignment.Bottom) {
        Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        if (count != null) {
            Text(
                count,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(start = 10.dp, bottom = 2.dp),
            )
        }
    }
}

/** The list did not load (often: the server is not reachable on first start). */
@Composable
private fun LoadFailed(error: String, serverUrl: String, retrying: Boolean, onRetry: () -> Unit, onOpenSettings: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        ErrorBox("Could not load the list of people: $error")
        Text("Server: $serverUrl", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            Button(onClick = onRetry, enabled = !retrying) { Text("Try again") }
            OutlinedButton(onClick = onOpenSettings) { Text("Change server") }
            if (retrying) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
        }
    }
}

/** One person: role stripe, avatar, name and "id · note"; the signed-in person has an accent ring. */
@Composable
private fun PersonaCard(p: Person, current: Boolean, busyId: String?, onPick: (Person) -> Unit) {
    val colors = MaterialTheme.colorScheme
    Surface(
        onClick = { onPick(p) },
        enabled = busyId == null,
        shape = RoundedCornerShape(10.dp),
        color = colors.surface,
        border = if (current) BorderStroke(2.dp, colors.primary) else BorderStroke(1.dp, colors.outline),
        modifier = Modifier
            .fillMaxWidth()
            .alpha(if (busyId != null && busyId != p.id) 0.55f else 1f)
            .semantics { selected = current },
    ) {
        Row(Modifier.height(IntrinsicSize.Min)) {
            Box(Modifier.width(4.dp).fillMaxHeight().background(roleColor(p.role)))
            Row(
                Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Avatar(p, size = 36)
                Column(Modifier.weight(1f).padding(start = 12.dp)) {
                    Text(p.name, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(
                        if (p.note.isEmpty()) p.id else "${p.id} · ${p.note}",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                when {
                    busyId == p.id -> CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    current -> Text("Signed in", style = MaterialTheme.typography.labelSmall, color = colors.primary)
                    else -> Spacer(Modifier)
                }
            }
        }
    }
}
