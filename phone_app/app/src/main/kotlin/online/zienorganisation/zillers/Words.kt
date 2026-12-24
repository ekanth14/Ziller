package online.zienorganisation.zillers

/** What the screen says: one or two words, below them what they mean right now, and at the wheel what turning it does. */
data class Words(val title: String, val lines: List<String>, val turn: String = "") {
    constructor(title: String, vararg lines: String, turn: String = "") : this(title, lines.filter { it.isNotEmpty() }, turn)
}

private const val START = "Turn the wheel to start"
private const val STOP = "Turn back to Off to stop"
private const val HOW_TO_PAIR = "Open the System page in ZILLERS on your PC, press Pair phone and scan the code"

val Mode.label: String get() = name.lowercase()

fun State.words(): Words {
    val request = request
    val results = shown
    return when {
        stage == Stage.NEW -> Words("Not paired", note, HOW_TO_PAIR)
        number != null -> Words(number.chunked(3).joinToString(" "), "Does your PC show the same number?", "Then confirm it there")
        stage == Stage.PAIRING -> Words("Pairing", note.ifEmpty { "Asking your PC" })
        reach == Reach.OFFLINE -> if (note.isEmpty()) Words("No internet", "This phone is offline") else Words("No connection", note)
        reach == Reach.SILENT -> Words("No answer", note, "Is your PC on and signed in to Windows?")
        status == null -> Words("Connecting", "Asking your PC")
        asking is Command.Start -> Words("Fingerprint", "Confirm the start on ${asking.mode.label}", "Touch the sensor")
        asking == Command.Stop -> Words("Stop?", status.afterStop())
        sent != null && status.on != On.OPENING -> Words(
            when (sent.command) {
                is Command.Start -> "Starting"
                is Command.Approve -> "Sign in"
                Command.Stop -> "Stopping"
            }, "Asking your PC")
        request != null -> Words(request.number.toString(), note, "Does your PC show this number?", "Only then sign in with your fingerprint")
        results != null -> results.words()
        else -> status.words(note)
    }
}

private fun Status.words(note: String): Words {
    val stop = if (on == On.TRADING || on == On.WAITING || on == On.CHECKS) STOP else ""
    return when {
        halted -> Words("Halted", why.ifEmpty { "Resume it on the PC with your password" }, turn = stop)
        on == On.CLOSED -> Words("Off", note.ifEmpty {
            when (tradeCount) { null, 0 -> "PC on, ZILLERS closed"; else -> "ZILLERS closed with ${count(tradeCount, "open trade")}" }
        }, turn = START)
        on == On.OPENING -> Words("Starting", "Opening ZILLERS on your PC")
        on == On.CHECKS -> Words("Starting", "${marks.count { it !in ".>" }} of ${marks.length} checks done", step, turn = STOP)
        on == On.STOPPING -> Words("Stopping", if (marks.isEmpty()) "Selling your open trades" else "The check that is running ends first")
        on == On.WAITING -> Words("Waiting", note.ifEmpty { why }, turn = STOP)
        on == On.TRADING -> trading(note)
        why.isNotEmpty() && note.isEmpty() -> Words("Not started", why, turn = "Turn the wheel to try again")
        note.isNotEmpty() -> Words("Off", note, turn = START)
        else -> Words("Off", when (tradeCount) {
            null, 0 -> "PC on, ZILLERS open"
            1 -> "1 trade is still open"
            else -> "$tradeCount trades are still open"
        }, turn = START)
    }
}

private fun Status.trading(note: String): Words {
    if (note.isNotEmpty() || why.isNotEmpty()) return Words("Trading", note.ifEmpty { why }, turn = STOP)
    val (watched, alone) = trades.orEmpty().partition { it.mode == mode }
    val where = "On ${mode?.label}, $coins coins" + if (watched.isEmpty()) "" else ", ${count(watched.size, "open trade")}"
    val left = when {
        alone.isEmpty() -> ""
        mode == Mode.TESTNET -> count(alone.size, "paper trade") + if (alone.size == 1) " has no protection now" else " have no protection now"
        else -> count(alone.size, "testnet trade") + if (alone.size == 1) " has only a stop-loss" else " have only a stop-loss"
    }
    return Words("Trading", where, left, turn = STOP)
}

/** What stopping does to the open trades: a running fleet sells them, without one they stay as they are. */
fun Status.afterStop(): List<String> {
    if (tradeCount == 0) return listOf("No trades are open.")
    if (on == On.TRADING) return sale()
    val targets = "Nothing sells at its target while ZILLERS is off."
    if (trades == null || trades.size != tradeCount) return listOf(
        if (trades == null) "The open trades can't be read right now." else "$tradeCount trades are open. These are the worst.",
        targets, "Testnet trades keep their stop-loss at the exchange.", "Paper trades have no protection until Paper runs again.")
    val testnet = trades.count { it.mode == Mode.TESTNET }
    val paper = trades.size - testnet
    return listOfNotNull(
        targets,
        when (testnet) { 0 -> null; 1 -> "1 testnet trade keeps its stop-loss at the exchange."; else -> "$testnet testnet trades keep their stop-loss at the exchange." },
        when (paper) { 0 -> null; 1 -> "1 paper trade has no protection until Paper runs again."; else -> "$paper paper trades have no protection until Paper runs again." })
}

fun Status.stopButton(): String = when {
    on != On.TRADING -> "Stop"
    tradeCount == 0 || onlyTestnetOnPaper -> "Stop trading"
    else -> "Sell and stop"
}

private val Status.known: Boolean get() = trades != null && trades.size == tradeCount

/** A paper fleet never sends an order to the exchange, so it sells none of these. */
private val Status.onlyTestnetOnPaper: Boolean get() = mode == Mode.PAPER && known && trades.orEmpty().all { it.mode == Mode.TESTNET }

private fun Status.sale(): List<String> {
    val first = when {
        known -> null
        trades == null -> "The open trades can't be read right now."
        else -> "$tradeCount trades are open. These are the worst."
    }
    if (mode == Mode.TESTNET) return listOfNotNull(first, "Everything is sold for USDT at the current price, also at a loss.")
    val testnet = trades.orEmpty().count { it.mode == Mode.TESTNET }
    return listOfNotNull(
        first,
        "Paper trades are sold at the current price, also at a loss.".takeUnless { onlyTestnetOnPaper },
        when {
            !known -> "Testnet trades stay open with their stop-loss. Only a Testnet run can sell them."
            testnet == 0 -> null
            testnet == 1 -> "1 testnet trade stays open with its stop-loss. Only a Testnet run can sell it."
            else -> "$testnet testnet trades stay open with their stop-loss. Only a Testnet run can sell them."
        })
}

fun count(n: Int, what: String) = if (n == 1) "1 $what" else "$n ${what}s"
