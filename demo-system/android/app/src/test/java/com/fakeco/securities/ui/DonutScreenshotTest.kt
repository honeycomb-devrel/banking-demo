package com.fakeco.securities.ui

import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.api.AllocationItem
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** Renders the allocation donut on the JVM. Pattern for the screen screenshot tests. */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class DonutScreenshotTest {
    @Test
    fun allocation() {
        captureRoboImage("build/outputs/roborazzi/Donut.png") {
            FakeCoTheme {
                Surface {
                    Donut(
                        listOf(
                            AllocationItem("Stocks", 55.0, 46316.35),
                            AllocationItem("Bonds", 25.0, 21052.89),
                            AllocationItem("Cash", 10.0, 8421.16),
                            AllocationItem("Real Estate", 6.0, 5052.69),
                            AllocationItem("Commodities", 4.0, 3368.46),
                        ),
                        Modifier.padding(16.dp),
                    )
                }
            }
        }
    }
}
