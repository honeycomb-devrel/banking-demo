// Small pieces of the chat: the web app's status colors and badge, message text, and icons.
package com.fakeco.securities.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** The web app's --ok, --warn, --bad, --info and --accent colors with their soft backgrounds (app.css). */
class ChatColors(
    val ok: Color, val okSoft: Color,
    val warn: Color, val warnSoft: Color,
    val bad: Color, val badSoft: Color,
    val info: Color, val infoSoft: Color,
    val surface2: Color,
    val bubbleUser: Color,
    val bubbleSupport: Color, val bubbleSupportBorder: Color,
)

private val LightColors = ChatColors(
    ok = Color(0xFF0F7A3D), okSoft = Color(0xFFDCF5E6),
    warn = Color(0xFF8A5A00), warnSoft = Color(0xFFFDF0CF),
    bad = Color(0xFFB3261E), badSoft = Color(0xFFFDE4E1),
    info = Color(0xFF14597A), infoSoft = Color(0xFFDFF1FA),
    surface2 = Color(0xFFEEF1F7),
    bubbleUser = Color(0xFF0B5FFF),
    bubbleSupport = Color(0xFFFFF1D6), bubbleSupportBorder = Color(0xFFF0C36D),
)

private val DarkColors = ChatColors(
    ok = Color(0xFF5FD68D), okSoft = Color(0xFF123222),
    warn = Color(0xFFF1C35A), warnSoft = Color(0xFF3A2D0C),
    bad = Color(0xFFFF8B82), badSoft = Color(0xFF421A18),
    info = Color(0xFF7CC8EC), infoSoft = Color(0xFF11303F),
    surface2 = Color(0xFF202938),
    bubbleUser = Color(0xFF3A6FE0),
    bubbleSupport = Color(0xFF3A2F16), bubbleSupportBorder = Color(0xFF7A5F22),
)

@Composable
fun chatColors(): ChatColors = if (isSystemInDarkTheme()) DarkColors else LightColors

/** Tone of a status, as TONES in the web's components/ui.tsx. */
private val TONES = mapOf(
    "filled" to "ok", "completed" to "ok", "ok" to "ok", "approved" to "ok",
    "pending" to "info", "proposed" to "info",
    "queued" to "accent", "processing" to "accent", "running" to "accent", "partially_filled" to "accent",
    "retrying" to "warn", "held" to "warn", "tool_timeout_recovered" to "warn", "returned" to "warn",
    "rejected" to "bad", "failed" to "bad", "dead_lettered" to "bad", "error" to "bad",
    "context_overflow" to "bad", "agent_bug" to "bad",
)

/** "partially_filled" → "Partially filled", like format.ts label(). */
fun statusLabel(s: String): String = s.replace('_', ' ').replace('.', ' ').replaceFirstChar { it.uppercase() }

@Composable
fun Badge(value: String, text: String? = null) {
    val c = chatColors()
    val (fg, bg) = when (TONES[value]) {
        "ok" -> c.ok to c.okSoft
        "warn" -> c.warn to c.warnSoft
        "bad" -> c.bad to c.badSoft
        "info" -> c.info to c.infoSoft
        "accent" -> MaterialTheme.colorScheme.primary to MaterialTheme.colorScheme.primaryContainer
        else -> MaterialTheme.colorScheme.onSurfaceVariant to c.surface2
    }
    Text(
        text ?: statusLabel(value),
        color = fg,
        fontSize = 12.sp,
        fontWeight = FontWeight.Bold,
        maxLines = 1,
        modifier = Modifier.background(bg, RoundedCornerShape(999.dp)).padding(horizontal = 9.dp, vertical = 2.dp),
    )
}

/** Message text: newlines break paragraphs; lines starting with "- " are bullets (web MessageText.tsx). */
@Composable
fun MessageText(text: String, color: Color = LocalContentColor.current) {
    Column {
        for (line in text.split("\n")) {
            val bullet = BULLET.matchEntire(line)
            when {
                bullet != null -> Row(Modifier.padding(start = 4.dp, top = 2.dp)) {
                    Text("•  ", color = color)
                    Text(bullet.groupValues[1], color = color)
                }
                line.isNotBlank() -> Text(line, color = color, modifier = Modifier.padding(vertical = 2.dp))
            }
        }
    }
}

private val BULLET = Regex("""^\s*[-•]\s+(.*)$""")

/** A 24×24 stroked outline icon from SVG path data, like the web's inline SVGs. */
private fun strokeIcon(name: String, pathData: String): ImageVector =
    ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).addPath(
        pathData = PathParser().parsePathString(pathData).toNodes(),
        stroke = SolidColor(Color.Black),
        strokeLineWidth = 2f,
        strokeLineCap = StrokeCap.Round,
        strokeLineJoin = StrokeJoin.Round,
    ).build()

val ThumbUpIcon = strokeIcon("ThumbUp", "M7 10v11H3V10zM7 10l4-8a2.5 2.5 0 0 1 2.5 2.7L13 8h6.2a2 2 0 0 1 2 2.4l-1.4 8a2 2 0 0 1-2 1.6H7")
val ThumbDownIcon = strokeIcon("ThumbDown", "M17 14V3h4v11zM17 14l-4 8a2.5 2.5 0 0 1-2.5-2.7L11 16H4.8a2 2 0 0 1-2-2.4l1.4-8A2 2 0 0 1 6.2 4H17")
val BackIcon = strokeIcon("Back", "M19 12H5M12 19l-7-7 7-7")
