package online.zienorganisation.zillers

import android.graphics.Paint
import android.graphics.Rect
import android.os.SystemClock
import android.text.format.DateFormat
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.CutCornerShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.LineBreak
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.lerp
import androidx.compose.ui.unit.sp
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlinx.coroutines.delay

val BRIGHT = Color(0xFFE9ECEF)
val STEEL = Color(0xFFC9CED4)
val QUIET = Color(0xFF9AA0A8)
val DARK = Color(0xFF2C3035)
val PLATE = Color(0xFF16191C)
private val NOTCH = Color(0xFF6B7178)
val GOOD = Color(0xFF2EE6A6)
private val WARN = Color(0xFFFFC56B)
val BAD = Color(0xFFFF5D7D)

/** What can be touched is cut like one facet of the wheel. */
val CUT = CutCornerShape(bottomEnd = 16.dp)

/** B612 was drawn for the screens in aircraft cockpits. */
private val B612 = FontFamily(Font(R.font.b612_regular), Font(R.font.b612_bold, FontWeight.Bold))
private val TEXT = TextStyle(fontFamily = B612, fontSize = 17.sp, lineHeight = 25.sp, color = STEEL)
val SMALL = TEXT.copy(fontSize = 16.sp, lineHeight = 22.sp)

/** For the words that belong to the drawing: with larger text on the phone they grow only to `most` units. */
@Composable
fun engraved(unit: Dp, most: Float, size: Int = 16): TextStyle =
    SMALL.copy(fontSize = with(LocalDensity.current) { minOf(size.sp.toDp(), unit * most).toSp() }, lineHeight = 1.35.em)

/** What the screen can ask for. */
interface Actions {
    fun turn(to: Int)
    fun scan()
    fun confirm(command: Command)
    fun ignore(request: SignIn)
    fun again()
    fun look(on: Boolean)
}

@Composable
fun Screen(state: State, still: Boolean, light: () -> Float, actions: Actions) = BoxWithConstraints(
    Modifier.fillMaxSize().background(Color.Black).windowInsetsPadding(WindowInsets.safeDrawing)) {
    val unit = (unit(maxWidth.value, maxHeight.value) ?: return@BoxWithConstraints).dp
    val words = state.words()
    val stopping = state.asking == Command.Stop
    val shown = state.shown
    // While the wheel can't be turned it is dark, and goes down as far as the texts and buttons above it need the room.
    val room = maxHeight - unit * (WHEEL_TOP + WHEEL_BELOW)
    val low = unit * 40
    val high = maxOf(room * .26f, low)
    var needs by remember { mutableStateOf(0.dp) }
    val sunk by animateFloatAsState(if (state.free) 0f else sinks(needs / unit, room / unit, high / unit, low / unit),
        if (still) snap() else tween(420), label = "room")
    val lit by animateFloatAsState(if (state.free) 1f else 0f, if (still) snap() else tween(420), label = "light")
    val checks = if (state.searching) "" else state.status?.marks.orEmpty()
    val at = movement(state.searching, '>' in checks, still)
    BackHandler(stopping) { state.status?.mode?.let { actions.turn(it.ordinal + 1) } }
    BackHandler(shown != null) { actions.look(false) }

    Box(Modifier.fillMaxSize().graphicsLayer { translationY = sunk * DEPTH * unit.toPx() }) {
        Wheel(state.position, free = state.free, marks = checks.length.takeIf { it > 0 } ?: 30,
            mark = { i -> mark(checks.getOrNull(i), i, at()).let { if (checks.isEmpty()) it else lerp(Color.Black, it, .5f + .5f * lit) } },
            tip = tip(state), turn = words.turn, unit = unit, still = still, light = { light() - 70 * sunk }, lit = { lit }, onTurn = actions::turn)
    }
    if (shown != null) Box(Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(unit * (WHEEL_TOP + WHEEL_BELOW - DEPTH))
        .pointerInput(Unit) { detectTapGestures { actions.look(false) } })              // a tap on the wheel brings it back
    // Everything above the wheel is as wide as its steel, so that both have the same edges.
    val steel = Modifier.align(Alignment.TopCenter).width(unit * (2 * RIM))
    Row(steel.padding(top = unit * 10)) {
        BasicText("ZILLERS", Modifier.weight(1f).alignByBaseline(), style = engraved(unit, most = 15f).copy(letterSpacing = 3.sp))
        BasicText(asOf(state), Modifier.alignByBaseline(), style = engraved(unit, most = 15f, size = 14))
    }
    Column(steel.layout { texts, space ->
        val wanted = texts.maxIntrinsicHeight(space.maxWidth)
        needs = wanted.toDp()
        val end = (room + unit * (DEPTH * sunk)).roundToPx()
        val top = minOf(lerp(high, low, sunk).roundToPx(), maxOf(low.roundToPx(), end - wanted))     // higher up when they need the room
        val all = texts.measure(space.copy(minHeight = 0, maxHeight = end - top))
        layout(all.width, top + all.height) { all.place(0, top) }
    }) {
        Title(words.title, unit * if (state.request != null) 92 else 40, unit * (2 * RIM), if (shown == null) BRIGHT else colour(words.title))
        Spacer(Modifier.height(unit * 8))
        val scroll = remember(if (shown == null) words.title else "") { ScrollState(0) }
        Column(Modifier.weight(1f, fill = false).fading(scroll).verticalScroll(scroll)) {
            if (stopping && state.note.isNotEmpty()) BasicText(state.note, Modifier.padding(bottom = 12.dp), style = TEXT.copy(color = WARN))
            Lines(words.lines)
            if (stopping) Trades(state.status?.trades.orEmpty())
            if (shown != null) Account(shown, state.status!!, unit)
            else state.results?.let { Today(it, unit) { actions.look(true) } }      // after the words: without room for both it gives way
        }
        if (stopping) Stop(state, actions) else Choices(state, actions)
    }
}

/** "as of 07:12" when the numbers are no longer from just now: the longer the app stays open, the less often it asks the PC. */
@Composable
private fun asOf(state: State): String {
    val now by produceState(SystemClock.elapsedRealtime(), state.heardAt) {
        while (true) {
            value = SystemClock.elapsedRealtime()
            delay(20_000)
        }
    }
    val age = state.age(now) ?: return ""
    return "as of " + DateFormat.getTimeFormat(LocalContext.current).format(Date(System.currentTimeMillis() - age))
}

/**
 * Large already, so it does not grow further with the phone's text size. Letters have some space to their left, which at
 * this size would look like a different edge than that of the small text: it is taken away. A long amount is written smaller.
 */
@Composable
private fun Title(text: String, size: Dp, wide: Dp, colour: Color) {
    val density = LocalDensity.current
    val resources = LocalContext.current.resources
    val (fits, space) = remember(text, size, wide, density) {
        with(density) {
            val pen = Paint().apply { typeface = resources.getFont(R.font.b612_regular); textSize = size.toPx() }
            val left = Rect().also { pen.getTextBounds(text, 0, 1, it) }.left
            val part = minOf(1f, wide.toPx() / (pen.measureText(text) - left))
            (size * part).toSp() to (left * part).roundToInt()
        }
    }
    BasicText(text, Modifier.offset { IntOffset(-space, 0) }.semantics { heading(); liveRegion = LiveRegionMode.Polite },
        style = TextStyle(fontFamily = B612, fontSize = fits, lineHeight = fits * 1.1f, color = colour), softWrap = false, maxLines = 1)
}

/** A list that goes on fades towards that side. */
private fun Modifier.fading(list: ScrollState) = drawWithContent {
    drawContent()
    val deep = 36.dp.toPx()
    if (list.canScrollBackward) drawRect(Brush.verticalGradient(listOf(Color.Black, Color.Transparent), 0f, deep), size = size.copy(height = deep))
    if (list.canScrollForward) drawRect(Brush.verticalGradient(listOf(Color.Transparent, Color.Black), size.height - deep, size.height),
        topLeft = Offset(0f, size.height - deep))
}

@Composable
private fun Lines(lines: List<String>) = Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
    val even = TEXT.copy(lineBreak = LineBreak.Heading)                     // no single word left over in the last line
    lines.forEachIndexed { i, line -> BasicText(line, style = if (i == 0) even else even.copy(color = QUIET)) }
}

@Composable
private fun Choices(state: State, actions: Actions) {
    val request = state.request
    when {
        state.stage == Stage.NEW -> Choice("Scan the code", actions::scan)
        state.reach == Reach.SILENT && state.stage == Stage.PAIRED -> Choice("Ask again", actions::again, "Pair again", actions::scan)
        state.shown != null -> Box(Modifier.padding(top = 22.dp)) { Facet("Back", { actions.look(false) }, ink = STEEL, steel = PLATE) }
        request != null -> Choice("Sign in", { actions.confirm(Command.Approve(request)) }, "That's not me", { actions.ignore(request) })
    }
}

@Composable
private fun Stop(state: State, actions: Actions) = Choice(
    state.status?.stopButton() ?: "Stop", { actions.confirm(Command.Stop) },
    "Keep it running", { state.status?.mode?.let { actions.turn(it.ordinal + 1) } })

/** One button, and below it what else is possible. */
@Composable
private fun Choice(first: String, onFirst: () -> Unit, other: String = "", onOther: () -> Unit = {}) = Column(Modifier.padding(top = 22.dp)) {
    Facet(first, onFirst)
    if (other.isNotEmpty()) Facet(other, onOther, ink = STEEL, steel = Color.Transparent)
}

@Composable
fun Trades(trades: List<Trade>) = Column(Modifier.padding(top = 14.dp)) {
    for (trade in trades) Line(trade.coin, trade.mode.label, trade.percent?.let { signed(it, String.format(Locale.ROOT, "%.2f%%", abs(it))) } ?: "no price")
}

/** Three columns, the same in every list. */
@Composable
fun Line(name: String, about: String, result: String) = Row(Modifier.fillMaxWidth().padding(vertical = 5.dp).clearAndSetSemantics {
    contentDescription = listOf(name, about, result).filter { it.isNotEmpty() }.joinToString()
}) {
    BasicText(name, Modifier.weight(1f), style = SMALL.copy(color = BRIGHT))
    BasicText(about, Modifier.weight(1f), style = SMALL.copy(color = QUIET))
    BasicText(result, Modifier.widthIn(min = 76.dp), style = SMALL.copy(textAlign = TextAlign.End, color = colour(result)), softWrap = false)
}

@Composable
private fun Facet(text: String, onClick: () -> Unit, ink: Color = Color.Black, steel: Color = STEEL) {
    val touch = remember { MutableInteractionSource() }
    val pressed by touch.collectIsPressedAsState()
    val bright = steel == STEEL
    Box(Modifier.fillMaxWidth().heightIn(min = if (bright) 58.dp else 52.dp)
        .clip(CUT)
        .background(if (bright && pressed) Color.White else steel)
        .clickable(touch, indication = null, role = Role.Button, onClick = onClick)
        .padding(horizontal = 18.dp, vertical = 12.dp), contentAlignment = Alignment.CenterStart) {
        BasicText(text, style = TEXT.copy(fontWeight = FontWeight.Bold, color = if (!bright && pressed) Color.White else ink))
    }
}

private fun tip(state: State): Color {
    val status = state.status?.takeIf { state.reach == Reach.HEARD } ?: return NOTCH
    return when {
        status.halted -> BAD
        status.on == On.TRADING -> GOOD
        status.on == On.WAITING -> WARN
        else -> NOTCH
    }
}

/** What moves: a light along the marks while the phone looks for the PC (its place), or the check that is running (how bright). */
@Composable
private fun movement(searching: Boolean, checking: Boolean, still: Boolean): () -> Float {
    if (still || !searching && !checking) return { if (checking) 1f else -9f }
    val endless = rememberInfiniteTransition(label = "marks")
    val at = if (searching) endless.animateFloat(-4f, 34f, infiniteRepeatable(tween(1300, easing = LinearEasing)), "search")
    else endless.animateFloat(.25f, 1f, infiniteRepeatable(tween(600), RepeatMode.Reverse), "check")
    return at::value
}

/** One mark per check of START ALL. */
private fun mark(check: Char?, i: Int, at: Float): Color = when (check) {
    null -> lerp(DARK, STEEL, (1 - abs(at - i) / 4).coerceIn(0f, 1f))
    '+' -> GOOD
    '!' -> WARN
    'x' -> BAD
    '>' -> lerp(DARK, BRIGHT, at)
    else -> DARK
}
