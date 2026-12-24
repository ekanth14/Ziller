package online.zienorganisation.zillers

import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.sign
import kotlin.math.sin

/** Off, Paper and Testnet, in degrees from the top. */
val POSITIONS = floatArrayOf(-42f, 0f, 42f)

// The wheel, measured from its centre in units of a 320th of the screen's width. All of it is on the screen.
const val HUB = 45f
const val HOLE = 42f                            // the steel begins under the hub
const val EDGE = 117f                           // between the face and the rim
const val RIM = 132f
val MARKS = 139.5f..146f
const val WORDS = 153f                          // where Off, Paper and Testnet stand
const val WHEEL_TOP = 186f                      // up to the end of what can be touched above the words
const val WHEEL_BELOW = 174f                    // down to the end of the screen, with a line of text under the wheel
const val DEPTH = 252f                          // how far it can go down, so that only its rim stays

/** The point at this angle and distance from the centre, to the right and down. */
fun spot(angle: Float, radius: Float): Pair<Float, Float> = Math.toRadians(angle.toDouble()).toFloat().let { radius * sin(it) to -radius * cos(it) }

/** All sizes on the screen are multiples of this. While a window changes its size, it can have no room at all: null. */
fun unit(width: Float, height: Float): Float? = minOf(width / 320, height / 640).takeIf { it > 0 }

/**
 * How far the wheel makes room for texts and buttons that need this much: 0 not at all, 1 down to its rim.
 * There is `room` above it, and while it goes down the title goes up from `high` to `low`.
 */
fun sinks(needs: Float, room: Float, high: Float, low: Float): Float {
    val far = ((needs + high - room) / (DEPTH + high - low)).coerceIn(0f, 1f)
    return if (WHEEL_BELOW - DEPTH * far < HUB + 8) 1f else far         // rather all the way than with its hub cut in two
}

fun nearest(angle: Float): Int = POSITIONS.indices.minBy { abs(POSITIONS[it] - angle) }

/** Beyond the last position the wheel gives way a little and never goes round. */
fun held(angle: Float): Float {
    val over = abs(angle) - POSITIONS.last()
    return if (over <= 0f) angle else sign(angle) * (POSITIONS.last() + 10f * (1f - exp(-over / 10f)))
}

/** Degrees from the top, clockwise, of a point beside the centre. */
fun angle(x: Float, y: Float): Float = Math.toDegrees(atan2(x, -y).toDouble()).toFloat()

/** The shorter way from one angle to another. */
fun turn(from: Float, to: Float): Float = (to - from).let { if (it > 180f) it - 360f else if (it < -180f) it + 360f else it }

/** The marks around the wheel: `n` of them from -135 to 135 degrees, with gaps. */
fun arc(n: Int): List<ClosedFloatingPointRange<Float>> {
    val gap = 0.3f                                          // of a mark and its gap together
    val pitch = 270f / (n - gap)
    return List(n) { -135f + it * pitch..-135f + (it + 1 - gap) * pitch }
}
