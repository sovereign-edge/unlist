// Copyright (c) 2026 Sovereign Edge Inc. MIT licence.
package com.sovereignedge.unlist.companion.ui

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

// The retro console, matching the dashboard: a dark teal board, panels drawn in a glowing
// outline (orange for what was found, teal for what is under way, mint for what is cleared),
// cream type and orange keys. Night is the look; day is the same board for bright places,
// chosen in Settings, not taken from the phone. Status colours are used for marks (dials,
// dots, outlines), never for running text. Every Material role is set here so none of
// Material's default purples can show through.

/** What the console look needs beyond Material's roles. */
data class Console(
    val day: Boolean,
    val pop: Color,     // orange: the keys you press, and what was found
    val onPop: Color,
    val teal: Color,    // under way
    val mint: Color,    // cleared
    val edge: Color,    // a panel that is none of the three
    val track: Color,   // the empty part of a dial or a switch
    val ok: Color,
    val warn: Color,
    val bad: Color,
)

private val Night = Console(
    day = false,
    pop = Color(0xFFF7941D), onPop = Color(0xFF1B1205),
    teal = Color(0xFF35C9B4), mint = Color(0xFF5FE3A1), edge = Color(0xFF23998F),
    track = Color(0xFF1B3B48),
    ok = Color(0xFF5FE3A1), warn = Color(0xFFFFC857), bad = Color(0xFFFF7A5C),
)

private val Day = Console(
    day = true,
    pop = Color(0xFFF08A12), onPop = Color(0xFF1B1205),
    teal = Color(0xFF0B7F86), mint = Color(0xFF1F7A4A), edge = Color(0xFF58B3AA),
    track = Color(0xFFD5E6E1),
    ok = Color(0xFF1F7A4A), warn = Color(0xFF875800), bad = Color(0xFFC93A1E),
)

val LocalConsole = staticCompositionLocalOf { Night }

/** Buttons are capsules, like the keys on the dashboard. */
val KeyShape = RoundedCornerShape(50)

private val NightScheme = run {
    val accent = Night.teal
    val bg = Color(0xFF0C2731)
    val card = Color(0xFF0C1D27)
    val raised = Color(0xFF12303C)
    val text = Color(0xFFF6ECD0)
    val muted = Color(0xFF8FB1B1)
    val line = Color(0xFF1D4350)
    darkColorScheme(
        primary = accent, onPrimary = Color(0xFF062025),
        primaryContainer = Color(0xFF0F3D44), onPrimaryContainer = Color(0xFFC9F2EC),
        inversePrimary = Day.teal,
        secondary = accent, onSecondary = Color(0xFF062025),
        secondaryContainer = Night.pop, onSecondaryContainer = Night.onPop,
        tertiary = Night.pop, onTertiary = Night.onPop,
        tertiaryContainer = raised, onTertiaryContainer = text,
        background = bg, onBackground = text,
        surface = card, onSurface = text,
        surfaceVariant = raised, onSurfaceVariant = muted,
        surfaceTint = accent,
        inverseSurface = text, inverseOnSurface = card,
        error = Night.bad, onError = Color(0xFF2B0E04),
        errorContainer = Color(0xFF3A1A12), onErrorContainer = Color(0xFFFFD9CB),
        outline = Color(0xFF2C6272), outlineVariant = line, scrim = Color.Black,
        surfaceBright = raised, surfaceDim = bg,
        surfaceContainerLowest = bg, surfaceContainerLow = card, surfaceContainer = card,
        surfaceContainerHigh = raised, surfaceContainerHighest = Color(0xFF173A47),
    )
}

private val DayScheme = run {
    val accent = Day.teal
    val bg = Color(0xFFE4F2EF)
    val card = Color(0xFFFFFDF5)
    val sunk = Color(0xFFEEF6F2)
    val text = Color(0xFF17303A)
    val muted = Color(0xFF587078)
    val line = Color(0xFFCFE3DD)
    lightColorScheme(
        primary = accent, onPrimary = Color(0xFFFFFDF5),
        primaryContainer = Color(0xFFCFE7E2), onPrimaryContainer = Color(0xFF07302F),
        inversePrimary = Night.teal,
        secondary = accent, onSecondary = Color(0xFFFFFDF5),
        secondaryContainer = Day.pop, onSecondaryContainer = Day.onPop,
        tertiary = Day.warn, onTertiary = Color(0xFFFFFDF5),
        tertiaryContainer = sunk, onTertiaryContainer = text,
        background = bg, onBackground = text,
        surface = card, onSurface = text,
        surfaceVariant = sunk, onSurfaceVariant = muted,
        surfaceTint = accent,
        inverseSurface = text, inverseOnSurface = card,
        error = Day.bad, onError = Color(0xFFFFFDF5),
        errorContainer = Color(0xFFF8DDD0), onErrorContainer = Color(0xFF4A1606),
        outline = Color(0xFF9FC7BF), outlineVariant = line, scrim = Color.Black,
        surfaceBright = card, surfaceDim = sunk,
        surfaceContainerLowest = card, surfaceContainerLow = card, surfaceContainer = card,
        surfaceContainerHigh = sunk, surfaceContainerHighest = line,
    )
}

@Composable
fun UnlistTheme(day: Boolean, content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalConsole provides if (day) Day else Night) {
        MaterialTheme(colorScheme = if (day) DayScheme else NightScheme, content = content)
    }
}

/** Status colour for a band level from `bandLevel`: 0 low, 1 moderate, 2 high or severe. */
@Composable
fun levelColor(level: Int): Color {
    val c = LocalConsole.current
    return when (level) { 0 -> c.ok; 1 -> c.warn; else -> c.bad }
}

/** A screen's name, the way the dashboard letters its titles: heavy italic with a hard orange drop. */
@Composable
fun Title(text: String, style: TextStyle, modifier: Modifier = Modifier) {
    val drop = with(LocalDensity.current) { 2.dp.toPx() }
    Text(
        text, modifier = modifier,
        style = style.copy(
            fontStyle = FontStyle.Italic, fontWeight = FontWeight.Black,
            shadow = Shadow(LocalConsole.current.pop, Offset(drop, drop), 0f),
        ),
    )
}

/** Switches throw orange when on, like the ones on the dashboard. */
@Composable
fun consoleSwitch() = LocalConsole.current.let { c ->
    SwitchDefaults.colors(
        checkedTrackColor = c.pop, checkedThumbColor = Color(0xFFFFFDF5), checkedBorderColor = c.pop,
        uncheckedTrackColor = c.track, uncheckedThumbColor = MaterialTheme.colorScheme.onSurfaceVariant,
        uncheckedBorderColor = MaterialTheme.colorScheme.outline,
    )
}
