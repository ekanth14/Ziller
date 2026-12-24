package online.zienorganisation.zillers

import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.TextStyle
import java.util.Locale
import kotlin.math.abs
import org.json.JSONArray
import org.json.JSONObject

/** What a number of closed trades have brought. */
data class Closed(val sum: Double, val trades: Int)

/** One line of what the net result is made of. */
data class Part(val name: String, val trades: String, val amount: String)

/** The account in a few numbers, the same as on the P&L page of the PC (build_short in cryptoscope/desk/pnl.py). */
data class Results(
    val rupees: Boolean,                    // else dollars, when the PC knows no exchange rate
    val start: Double,                      // what the account began with
    val since: LocalDate?,                  // and when
    val all: Map<Mode, Closed>,             // the closed trades since then
    val today: Map<Mode, Closed>,
    val won: Int,                           // how many of them made money
    val open: Double?,                      // what the open trades would add right now; null while a price is missing
    val days: List<Closed>,                 // the last seven days, today last
    val date: LocalDate,                    // today, as the PC counts its days
) {
    val net = all.values.sumOf { it.sum } + (open ?: 0.0)
    val ofToday = days.last().sum           // not the sum by mode: the PC rounds each one, and the bar must say the same
    private val count = all.values.sumOf { it.trades }

    /** On how many of the last seven days trades were closed. */
    val active = days.count { it.trades > 0 }

    /** From four digits on, paise and cents say nothing any more. All amounts are written alike. */
    private val whole = (days.map { it.sum } + all.values.map { it.sum } + net + (open ?: 0.0)).any { abs(it) >= 1000 }

    /** An amount with its sign, in rupees with Indian grouping. */
    fun money(amount: Double): String {
        val digits = String.format(Locale.ROOT, if (whole) "%.0f" else "%.2f", abs(amount))
        if (digits.none { it in '1'..'9' }) return if (rupees) "₹0" else "$0"
        val units = digits.substringBefore('.')
        val groups = units.dropLast(3).reversed().chunked(if (rupees) 2 else 3).map { it.reversed() }.reversed() + units.takeLast(3)
        return signed(amount, (if (rupees) "₹" else "$") + groups.joinToString(",") + digits.drop(units.length))
    }

    fun words() = Words(money(net),
        if (since == null || start <= 0) "" else {
            val day = since.format(DateTimeFormatter.ofPattern(if (since.year == date.year) "d MMMM" else "d MMMM yyyy", Locale.ENGLISH))
            signed(net, String.format(Locale.ROOT, "%.2f%%", abs(net / start * 100))) + " since $day"
        },
        if (count == 0) "No trades closed yet" else "$won of $count trades won",
        if (open == null) "Without the open trades, because a price is missing" else "")

    /** What the amount of today is made of. The wheel may stand on the other mode. */
    val made: String
        get() {
            val modes = today.filterValues { it.trades > 0 }.keys
            return when (modes.size) {
                0 -> "no trades closed today"
                1 -> "closed today on ${modes.first().label}"
                else -> "closed today, paper and testnet"
            }
        }

    /** What the net result is made of, with this many open trades (null: not known). A closed ZILLERS has only `left` them open:
     *  one may have been sold at its stop-loss at the exchange since, and nobody here knows. */
    fun parts(open: Int?, left: Boolean = false): List<Part> = all.toSortedMap().map { (mode, closed) ->
        Part(mode.label.replaceFirstChar(Char::uppercase), "${closed.trades} closed", money(closed.sum))
    } + if (open == 0) emptyList() else listOf(Part(
        if (left) "Left open" else "Still open", open?.let { count(it, "trade") } ?: "", this.open?.let(::money) ?: "no price"))

    fun day(i: Int): String {
        val name = when (days.lastIndex - i) { 0 -> "Today"; 1 -> "Yesterday"; else -> weekday(i, TextStyle.FULL) }
        return name + ", " + days[i].trades.let { if (it == 0) "no trades" else count(it, "trade") }
    }

    fun weekday(i: Int, style: TextStyle = TextStyle.SHORT): String =
        date.minusDays((days.lastIndex - i).toLong()).dayOfWeek.getDisplayName(style, Locale.ENGLISH)

    companion object {
        /** Null when this version of the app does not understand it. */
        fun read(m: JSONObject): Results? {
            val closed = m.optJSONObject("closed") ?: return null
            val days = m.optJSONArray("days")?.rows()?.map { Closed(it.optDouble(0), it.optInt(1)) }?.ifEmpty { null } ?: return null
            fun books(at: Int) = Mode.entries.mapNotNull { mode ->
                closed.optJSONArray(mode.name)?.let { mode to Closed(it.optDouble(at), it.optInt(at + 1)) }
            }.toMap()
            return Results(
                rupees = m.optString("cur") == "INR",
                start = m.optDouble("start"),
                since = if (m.isNull("since")) null else LocalDate.ofEpochDay(m.optLong("since")),
                all = books(0), today = books(2), won = m.optInt("won"),
                open = m.optDouble("open").takeUnless(Double::isNaN),
                days = days, date = LocalDate.ofEpochDay(m.optLong("day")),
            )
        }
    }
}

/** With its sign in front. Nothing stands before a zero. */
fun signed(value: Double, text: String): String = if (text.none { it in '1'..'9' }) text else (if (value < 0) "−" else "+") + text

fun JSONArray.rows(): List<JSONArray> = (0 until length()).mapNotNull(::optJSONArray)

/** Where the zero line is, and where each day's bar ends: 0 is the upper edge, 1 the lower one, and all days have the same scale. */
fun bars(days: List<Closed>): Pair<Float, List<Float>> {
    val top = maxOf(0.0, days.maxOf { it.sum })
    val range = top - minOf(0.0, days.minOf { it.sum })
    fun at(sum: Double) = if (range == 0.0) 1f else ((top - sum) / range).toFloat()
    return at(0.0) to days.map { at(it.sum) }
}
