package online.zienorganisation.zillers

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.abs

/** Under the words on the main screen: what today has brought. It leads to the whole account. */
@Composable
fun Today(results: Results, unit: Dp, onClick: () -> Unit) {
    val touch = remember { MutableInteractionSource() }
    val pressed by touch.collectIsPressedAsState()
    val amount = results.money(results.ofToday)
    Column(Modifier.padding(top = 24.dp).fillMaxWidth().clip(CUT).background(if (pressed) DARK else PLATE)
        .clickable(touch, indication = null, onClickLabel = "Show the account", role = Role.Button, onClick = onClick)
        .padding(horizontal = 18.dp, vertical = 14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            BasicText(amount, Modifier.weight(1f), style = engraved(unit, most = 26f, size = 26).copy(color = colour(amount)))
            val (zero, ends) = remember(results.days) { bars(results.days) }
            if (results.active > 1) Row(Modifier.size(64.dp, 30.dp)) {
                for ((i, end) in ends.withIndex()) Box(Modifier.weight(1f).fillMaxHeight().bar(zero, end, wide = 5.dp, lit = i == ends.lastIndex))
            }
        }
        BasicText(results.made, style = SMALL.copy(color = QUIET))
    }
}

/** The last seven days, what the result is made of, and the trades that are still open. */
@Composable
fun Account(results: Results, status: Status, unit: Dp) = Column {
    if (results.active > 0) Days(results, unit)
    Column(Modifier.padding(top = 16.dp)) {
        for (part in results.parts(status.tradeCount, left = status.on == On.CLOSED)) Line(part.name, part.trades, part.amount)
    }
    Trades(status.trades.orEmpty())
}

/** A bar for each day. The others step back behind the one whose amount stands above them. */
@Composable
private fun Days(results: Results, unit: Dp) {
    var chosen by remember(results.date) { mutableIntStateOf(results.days.lastIndex) }
    val amount = results.money(results.days[chosen].sum)
    Row(Modifier.padding(top = 26.dp, bottom = 14.dp).clearAndSetSemantics { }, Arrangement.spacedBy(12.dp)) {     // the bars say the same
        BasicText(results.day(chosen), Modifier.weight(1f), style = SMALL.copy(color = BRIGHT))
        BasicText(amount, style = SMALL.copy(color = colour(amount)))
    }
    val (zero, ends) = remember(results.days) { bars(results.days) }
    Row(Modifier.selectableGroup()) {
        for ((i, end) in ends.withIndex()) Column(Modifier.weight(1f)
            .selectable(i == chosen, interactionSource = null, indication = null, role = Role.RadioButton) { chosen = i }) {
            Box(Modifier.fillMaxWidth().height(96.dp).bar(zero, end, wide = 29.dp, lit = i == chosen, cuts = true))
            BasicText(results.weekday(i), Modifier.fillMaxWidth().padding(top = 6.dp, bottom = 4.dp).clearAndSetSemantics {
                contentDescription = results.day(i) + ", " + results.money(results.days[i].sum)
            }, style = engraved(unit, most = 14f, size = 14).copy(textAlign = TextAlign.Center, color = if (i == chosen) BRIGHT else QUIET))
        }
    }
}

/** Green for a gain, red for a loss. The sign says it, too. */
fun colour(amount: String) = when (amount.first()) { '+' -> GOOD; '−' -> BAD; else -> STEEL }

/** One day of the chart, on the zero line that runs through all of them. */
private fun Modifier.bar(zero: Float, end: Float, wide: Dp, lit: Boolean, cuts: Boolean = false) = drawBehind {
    val least = 3.dp.toPx()                                                 // a small amount can still be seen
    fun y(at: Float) = least + at * (size.height - 2 * least)
    drawRect(DARK, Offset(0f, y(zero)), Size(size.width, 1.dp.toPx()))
    if (end == zero) return@drawBehind
    val long = maxOf(least, abs(y(end) - y(zero)))
    val top = if (end < zero) y(zero) - long else y(zero)
    val left = (size.width - wide.toPx()) / 2
    drawRect(if (end < zero) GOOD else BAD, Offset(left, top), Size(wide.toPx(), long), alpha = if (lit) 1f else .45f)
    if (cuts) {                                                             // like the marks around the wheel
        val pitch = 11.dp.toPx()
        var cut = pitch
        while (cut < long) {
            drawRect(Color.Black, Offset(left, if (end < zero) y(zero) - cut else y(zero) + cut - 3.dp.toPx()), Size(wide.toPx(), 3.dp.toPx()))
            cut += pitch
        }
    }
}
