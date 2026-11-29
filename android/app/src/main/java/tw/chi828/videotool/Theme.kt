package tw.chi828.videotool

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

@Composable
fun appColors(): ColorScheme =
    if (UiPrefs.theme == "dark" || (UiPrefs.theme == "system" && isSystemInDarkTheme())) darkColorScheme(primary = Color(0xFF8AB4F8), secondary = Color(0xFF8AB4F8))
    else lightColorScheme(primary = Color(0xFF2F6FDB), secondary = Color(0xFF2F6FDB))
