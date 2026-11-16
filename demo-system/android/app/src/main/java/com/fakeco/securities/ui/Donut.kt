package com.fakeco.securities.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.fakeco.securities.api.AllocationItem

/** Allocation donut with a legend (asset class, percent, value), like the web's Donut. */
@Composable
fun Donut(items: List<AllocationItem>, modifier: Modifier = Modifier, compact: Boolean = false) {
    val colors = items.map { assetColor(it.assetClass) }
    val track = MaterialTheme.colorScheme.outline
    val total = items.sumOf { it.percent }.takeIf { it > 0 } ?: 1.0
    val diameter = if (compact) 96.dp else 140.dp
    Row(modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Canvas(Modifier.size(diameter)) {
            val stroke = size.minDimension * 0.18f
            val inset = stroke / 2
            val arcSize = Size(size.width - stroke, size.height - stroke)
            drawArc(track, 0f, 360f, false, Offset(inset, inset), arcSize, style = Stroke(stroke))
            var start = -90f
            items.forEachIndexed { i, item ->
                val sweep = (item.percent / total * 360).toFloat()
                drawArc(colors[i], start, sweep, false, Offset(inset, inset), arcSize, style = Stroke(stroke))
                start += sweep
            }
        }
        Spacer(Modifier.width(16.dp))
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            items.forEachIndexed { i, item ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(10.dp).background(colors[i], CircleShape))
                    Spacer(Modifier.width(8.dp))
                    Text(item.assetClass, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.width(108.dp))
                    Text("${num(item.percent)}%", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium)
                    if (!compact) {
                        Spacer(Modifier.width(8.dp))
                        Text(usd(item.value), color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}
