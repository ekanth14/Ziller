package online.zienorganisation.zillers

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.VibratorManager
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.Dp
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.sin

private const val FACETS = 72
private const val WIDE = 58f                    // what can be touched around each word
private const val HIGH = WHEEL_TOP - WORDS

private val NAMES = listOf("Off", "Paper", "Testnet")

/**
 * The start wheel: turned steel with the positions Off, Paper and Testnet. The light in the room stands still while the
 * facets pass through it. It follows the finger, and otherwise stands where ZILLERS is (`position`).
 * `light`, `mark` and `lit` (1: it can be turned, 0: dark) are read while drawing: when only they change, nothing is laid
 * out again.
 */
@Composable
fun BoxScope.Wheel(
    position: Int, free: Boolean, marks: Int, mark: (Int) -> Color, tip: Color, turn: String, unit: Dp, still: Boolean,
    light: () -> Float, lit: () -> Float, onTurn: (Int) -> Unit,
) {
    var turned by remember { mutableFloatStateOf(POSITIONS[position]) }
    var hand by remember { mutableIntStateOf(0) }           // counts every time it is taken and let go; odd: in hand
    val feel = LocalContext.current.let { remember { Feel(it) } }
    val steel = remember { Steel() }
    val letter = remember(unit) { Letter() }
    val arc = remember(marks) { arc(marks) }
    val mayTurn by rememberUpdatedState(free)
    val letGo by rememberUpdatedState(onTurn)

    LaunchedEffect(position, hand) {
        val target = POSITIONS[position]
        val way = abs(target - turned)
        if (hand % 2 == 1 || way == 0f) return@LaunchedEffect
        if (still) turned = target
        else animate(turned, target, animationSpec = tween(120 + (6 * way).toInt(), easing = FastOutSlowInEasing)) { value, _ -> turned = value }
        if (free) feel.click()
    }

    Box(Modifier
        .align(Alignment.BottomCenter)
        .requiredSize(unit * 320, unit * (WHEEL_TOP + WHEEL_BELOW))
        .selectableGroup()
        .pointerInput(unit) {
            fun from(p: Offset) = p - Offset(size.width / 2f, WHEEL_TOP * unit.toPx())
            awaitEachGesture {
                val down = awaitFirstDown()
                val start = from(down.position)
                if (!mayTurn || hypot(start.x, start.y) !in HUB / 2 * unit.toPx()..(RIM + 20) * unit.toPx()) return@awaitEachGesture
                var finger = angle(start.x, start.y)
                var pulled = turned
                var taken = false
                drag(down.id) { change ->
                    if (!taken) hand++
                    taken = true
                    val at = from(change.position).let { angle(it.x, it.y) }
                    pulled += turn(finger, at)
                    finger = at
                    change.consume()
                    val next = held(pulled)
                    if ((next / 5).roundToInt() != (turned / 5).roundToInt()) feel.tick()
                    turned = next
                }
                if (taken) {
                    letGo(nearest(turned))
                    hand++
                }
            }
        }
        .drawBehind {
            val u = unit.toPx()
            val centre = Offset(size.width / 2, WHEEL_TOP * u)
            steel.shape(centre, u, turned, light())
            drawIntoCanvas { steel.draw(it.nativeCanvas) }
            drawCircle(Color.Black, (RIM + 1) * u, centre, style = Stroke(3 * u))           // smooth edges
            drawCircle(Color(0xFF0C0D0F), EDGE * u, centre, style = Stroke(.9f * u))
            ring(Color.Black, centre, 78 * u, (RIM - 4) * u, turned - 2.3f, 4.6f)            // the notch and its tip
            ring(tip, centre, EDGE * u, (RIM - 4) * u, turned - 2.3f, 4.6f)
            drawCircle(Color(0xFF0A0B0C), HUB * u, centre)
            letter.draw(this, centre, u * .7f)
            drawCircle(Color.Black, (RIM + 1) * u, centre, alpha = .6f * (1 - lit()))
            for ((i, at) in arc.withIndex()) ring(mark(i), centre, MARKS.start * u, MARKS.endInclusive * u, at.start, at.endInclusive - at.start)
        }) {
        val style = engraved(unit, most = 13.5f)
        for ((i, name) in NAMES.withIndex()) {
            val here = i == position
            val (x, y) = spot(POSITIONS[i], WORDS)
            // each word begins where its position points; what can be touched goes on outwards
            Box(Modifier
                .offset(unit * (160 + x - WIDE * (2 - i) / 2), unit * (WHEEL_TOP + y - HIGH))
                .requiredSize(unit * WIDE, unit * HIGH)
                .graphicsLayer { alpha = .4f + .6f * lit() }
                .selectable(selected = here, enabled = free, role = Role.RadioButton, interactionSource = null, indication = null) { onTurn(i) },
                contentAlignment = listOf(Alignment.BottomEnd, Alignment.BottomCenter, Alignment.BottomStart)[i]) {
                BasicText(name, style = style.copy(color = if (here) BRIGHT else QUIET))
            }
        }
        BasicText(turn, Modifier.align(Alignment.BottomCenter).padding(bottom = unit * 12).graphicsLayer { alpha = lit() },
            style = engraved(unit, most = 18f).copy(color = QUIET))
    }
}

/** A piece of a ring; degrees from the top, clockwise. */
private fun DrawScope.ring(colour: Color, centre: Offset, inner: Float, outer: Float, start: Float, sweep: Float) {
    val r = (inner + outer) / 2
    drawArc(colour, start - 90, sweep, useCenter = false, topLeft = centre - Offset(r, r), size = Size(2 * r, 2 * r), style = Stroke(outer - inner))
}

/** 72 facets on the rim and 72 on the face, each flat and as bright as its angle to the light makes it. */
private class Steel {
    private val points = FloatArray(FACETS * 2 * 12)
    private val colours = IntArray(FACETS * 2 * 6)
    private val paint = Paint()
    private val sines = FloatArray(FACETS + 1)
    private val cosines = FloatArray(FACETS + 1)
    private var p = 0
    private var c = 0

    fun shape(centre: Offset, u: Float, turned: Float, light: Float) {
        p = 0
        c = 0
        for (i in 0..FACETS) {
            sines[i] = sin(rad(i * 5 + turned))
            cosines[i] = cos(rad(i * 5 + turned))
        }
        for (i in 0 until FACETS) {
            val from = i * 5 + turned
            val own = (i * 37 % 11) / 11f                       // no two neighbours are cut alike
            val face = cos(rad(2 * (from - 28 - light))) * .5f + .5f
            val rim = cos(rad(from + 20 - light)) * .5f + .5f
            facet(centre, u, i, RIM, EDGE, 30 + 190 * rim * rim * rim + 18 * own)
            facet(centre, u, i, EDGE, HOLE, 46 + 150 * face * face + 26 * own)
        }
    }

    /** Two triangles, a little darker towards the centre. */
    private fun facet(o: Offset, u: Float, i: Int, outer: Float, inner: Float, grey: Float) {
        val light = grey(grey)
        val dark = grey(grey * .84f)
        point(o, i, outer * u, light); point(o, i + 1, outer * u, light); point(o, i + 1, inner * u, dark)
        point(o, i, outer * u, light); point(o, i + 1, inner * u, dark); point(o, i, inner * u, dark)
    }

    private fun point(o: Offset, i: Int, r: Float, colour: Int) {
        points[p++] = o.x + r * sines[i]
        points[p++] = o.y - r * cosines[i]
        colours[c++] = colour
    }

    private fun grey(value: Float): Int {
        val v = value.coerceIn(20f, 240f).toInt()
        return 0xFF shl 24 or (v shl 16) or (v + 2 shl 8) or v + 5
    }

    fun draw(canvas: Canvas) =
        canvas.drawVertices(Canvas.VertexMode.TRIANGLES, points.size, points, 0, null, 0, colours, 0, null, 0, 0, paint)

    private fun rad(degrees: Float) = degrees * (Math.PI / 180).toFloat()
}

/** The Z of ZILLERS in the hub, folded from three pieces of steel. */
private class Letter {
    private val pieces = listOf(
        Color(0xFFE3E7EB) to floatArrayOf(-32f, -34f, 34f, -34f, 24f, -18f, -32f, -18f),
        Color(0xFFA4ABB3) to floatArrayOf(34f, -34f, 34f, -24f, -12f, 18f, -34f, 34f, -34f, 24f, 12f, -18f),
        Color(0xFF747B83) to floatArrayOf(-24f, 18f, 32f, 18f, 32f, 34f, -34f, 34f))
    private var paths = emptyList<Path>()

    fun draw(scope: DrawScope, centre: Offset, u: Float) {
        if (paths.isEmpty()) paths = pieces.map { (_, xy) ->
            Path().apply {
                moveTo(centre.x + xy[0] * u, centre.y + xy[1] * u)
                for (i in 2 until xy.size step 2) lineTo(centre.x + xy[i] * u, centre.y + xy[i + 1] * u)
                close()
            }
        }
        for ((i, path) in paths.withIndex()) scope.drawPath(path, pieces[i].first)
    }
}

/** The wheel can be felt: a faint tick for every facet, a click when it falls into place. Follows the phone's own setting. */
private class Feel(context: Context) {
    private val motor = context.getSystemService(VibratorManager::class.java).defaultVibrator
    private val touch = VibrationAttributes.createForUsage(VibrationAttributes.USAGE_TOUCH)
    private val fine = motor.areAllPrimitivesSupported(VibrationEffect.Composition.PRIMITIVE_LOW_TICK, VibrationEffect.Composition.PRIMITIVE_CLICK)
    private val tick = effect(VibrationEffect.Composition.PRIMITIVE_LOW_TICK, .4f, VibrationEffect.EFFECT_TICK)
    private val click = effect(VibrationEffect.Composition.PRIMITIVE_CLICK, 1f, VibrationEffect.EFFECT_CLICK)

    private fun effect(primitive: Int, strength: Float, simple: Int) =
        if (fine) VibrationEffect.startComposition().addPrimitive(primitive, strength).compose() else VibrationEffect.createPredefined(simple)

    fun tick() = motor.vibrate(tick, touch)
    fun click() = motor.vibrate(click, touch)
}
