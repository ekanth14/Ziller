package online.zienorganisation.zillers

import org.json.JSONObject

enum class Mode { PAPER, TESTNET }

enum class On { CLOSED, OPENING, OFF, CHECKS, STOPPING, TRADING, WAITING }

/** An open trade and what it would bring right now, after fees; null while the price is unknown. */
data class Trade(val coin: String, val mode: Mode, val percent: Double?)

/** Somebody wants to sign in on the PC, which shows this number. */
data class SignIn(val id: String, val number: Int)

/** What became of a command. */
data class Outcome(val number: String, val ok: Boolean, val why: String)

/** How ZILLERS stands, as the PC reports it (cryptoscope/desk/phone_control.py). */
data class Status(
    val on: On,
    val mode: Mode? = null,
    val halted: Boolean = false,
    val coins: Int = 0,
    val marks: String = "",                 // one character per check of START ALL: . > + ! x -
    val step: String = "",
    val why: String = "",
    val trades: List<Trade>? = null,        // null: not known
    val tradeCount: Int? = null,
    val results: Results? = null,           // null: not known, or a start or stop is under way
    val signIn: SignIn? = null,
    val last: Outcome? = null,
) {
    companion object {
        /** Null when this version of the app does not understand it. */
        fun read(m: JSONObject): Status? {
            val open = m.optJSONArray("open")
            val on = On.entries.find { it.name.equals(m.optString("on"), ignoreCase = true) } ?: return null
            return Status(
                on = on,
                mode = mode(m.optString("mode")),
                halted = m.optBoolean("halt"),
                coins = m.optInt("coins"),
                marks = m.optString("marks"),
                step = m.optString("step"),
                why = m.optString("why"),
                trades = open?.rows()?.mapNotNull { row ->
                    mode(row.optString(1))?.let { Trade(row.optString(0), it, row.optDouble(2).takeUnless(Double::isNaN)) }
                },
                tradeCount = if (open == null) null else m.optInt("open_n", open.length()),
                results = if (on == On.OPENING || on == On.CHECKS || on == On.STOPPING) null else m.optJSONObject("pnl")?.let(Results::read),
                signIn = m.optJSONObject("signin")?.let { SignIn(it.optString("id"), it.optInt("num")) },
                last = m.optJSONObject("last")?.let { Outcome(it.optString("n"), it.optBoolean("ok"), it.optString("why")) },
            )
        }

        private fun mode(name: String) = Mode.entries.find { it.name == name }
    }
}

/** What the phone can ask for. Nothing else exists: no LIVE, no resume after a halt, no settings. */
sealed interface Command {
    data class Start(val mode: Mode) : Command
    data object Stop : Command
    data class Approve(val request: SignIn) : Command

    /** The text that gets signed. `time` is the PC's, `number` makes the command work only once. */
    fun payload(time: Long, number: String): JSONObject {
        val body = JSONObject().put("v", 1).put("t", time).put("n", number)
        return when (this) {
            is Start -> body.put("a", "start").put("m", mode.name)
            Stop -> body.put("a", "stop")
            is Approve -> body.put("a", "signin").put("id", request.id).put("num", request.number)
        }
    }
}

data class Sent(val command: Command, val number: String)

enum class Stage { NEW, PAIRING, PAIRED }

enum class Reach { ASKING, HEARD, SILENT, OFFLINE }

/** Everything the screen shows. */
data class State(
    val stage: Stage,
    val reach: Reach = Reach.ASKING,
    val number: String? = null,             // the six digits while pairing
    val status: Status? = null,
    val asking: Command? = null,            // waits for the finger
    val sent: Sent? = null,                 // waits for the PC
    val note: String = "",                  // what just happened or did not work
    val ignored: String? = null,            // a sign-in request the owner put aside
    val looking: Boolean = false,           // the owner looks at the results
    val at: Double? = null,                 // the PC's clock in its last message, and when that arrived here
    val heardAt: Long = 0,
) {
    /** The PC asks for a sign-in and nothing more urgent is on the screen. */
    val request: SignIn?
        get() = status?.signIn?.takeIf { stage == Stage.PAIRED && reach == Reach.HEARD && it.id != ignored && sent == null &&
            (asking == null || asking is Command.Approve) }

    /** The results of the account, while nothing is under way. */
    val results: Results?
        get() = status?.results?.takeIf { stage == Stage.PAIRED && reach == Reach.HEARD && asking == null && sent == null && request == null }

    /** They have the screen to themselves. */
    val shown: Results? get() = results.takeIf { looking }

    /** The wheel can be turned. */
    val free: Boolean
        get() = stage == Stage.PAIRED && reach == Reach.HEARD && status != null && asking != Command.Stop && request == null && shown == null

    val searching: Boolean
        get() = stage != Stage.NEW && number == null && (reach == Reach.ASKING || reach == Reach.HEARD && status == null)

    /** Where the wheel stands: 0 Off, 1 Paper, 2 Testnet. */
    val position: Int
        get() = when (val command = asking.takeUnless { it is Command.Approve } ?: sent?.command.takeUnless { it is Command.Approve }) {
            is Command.Start -> place(command.mode)
            Command.Stop -> 0
            else -> when (status?.on) {
                On.OPENING, On.CHECKS, On.TRADING, On.WAITING -> status.mode?.let(::place) ?: 0
                else -> 0
            }
        }
}

private fun place(mode: Mode) = mode.ordinal + 1

/** The PC's time in whole seconds. The phone's own clock may be wrong, and the PC refuses commands older than two minutes. */
fun State.pcTime(now: Long): Long? = at?.let { (it + (now - heardAt) / 1000.0).toLong() }

/** How old the numbers on the screen are in milliseconds, once that is worth saying. */
fun State.age(now: Long): Long? =
    (now - heardAt).takeIf { it > 150_000 && status != null && stage == Stage.PAIRED && reach == Reach.HEARD }

/** The state when a command got no answer. While the PC opens ZILLERS it reports by itself how that went. */
fun State.unanswered(number: String): State = if (sent?.number != number || status?.on == On.OPENING) this else copy(
    reach = Reach.SILENT, sent = null, note = when (sent.command) {
        is Command.Start -> "ZILLERS may not have started"
        Command.Stop -> "ZILLERS may still be running"
        is Command.Approve -> ""
    })

/** The state while the phone asks once more. */
fun State.again(): State = copy(reach = Reach.ASKING, status = null, asking = null, sent = null, note = "")

/** The state after a message from the PC. `now` is the phone's running time in milliseconds. */
fun State.heard(message: JSONObject, now: Long): State {
    val t = message.optDouble("t")
    if (t.isNaN() || at != null && t < at) return this
    val here = copy(at = t, heardAt = now)
    return when (message.optString("k")) {
        "status" -> if (stage != Stage.PAIRED) this else Status.read(message)?.let(here::reported) ?: this
        "paired" -> if (number == null) this else here.copy(stage = Stage.PAIRED, reach = Reach.HEARD, number = null, note = "")
        "gone" -> State(Stage.NEW, note = message.optString("why").ifEmpty {
            if (stage == Stage.PAIRED) "This phone was removed on the PC" else "Pairing was cancelled on the PC"
        })
        else -> this
    }
}

private fun State.reported(new: Status): State {
    val answer = new.last?.takeIf { it.number == sent?.number }
    val question = asking.takeUnless { it is Command.Approve && it.request != new.signIn }
    return copy(
        reach = Reach.HEARD, status = new, asking = question, looking = looking && new.results != null,
        sent = if (answer == null) sent else null,
        note = when {
            answer == null -> if (new.on == status?.on && (new.signIn == null || new.signIn == status.signIn)) note else ""
            !answer.ok -> answer.why
            sent?.command is Command.Approve -> answer.why
            else -> ""
        },
    )
}

/** The state after the wheel was let go at `to`. */
fun State.turned(to: Int): State {
    val open = copy(asking = null, note = "")
    if (stage != Stage.PAIRED || reach != Reach.HEARD || status == null || sent != null) return this
    val stands = open.position
    return when {
        to == stands -> if (asking == null || asking is Command.Approve) this else open
        to == 0 -> open.copy(asking = Command.Stop)
        status.halted -> open
        stands != 0 || status.on == On.STOPPING -> open.copy(note = "Turn to Off first")
        else -> open.copy(asking = Command.Start(Mode.entries[to - 1]))
    }
}
