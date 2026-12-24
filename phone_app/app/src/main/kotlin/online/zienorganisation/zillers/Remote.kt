package online.zienorganisation.zillers

import android.app.Application
import android.content.Context
import android.os.Build
import android.os.SystemClock
import androidx.core.content.edit
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.IOException
import java.security.GeneralSecurityException
import java.security.SecureRandom
import java.security.Signature
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

private const val ANSWER_MS = 8_000L            // the PC answers in one or two seconds
private const val LONGEST_MS = 900_000L         // the PC (phone_link/link.py) accepts no more
private const val REFUSED_MS = 60_000L
private const val FRESH_MS = 60_000L            // amounts older than this are asked for again

/**
 * How long until the next hello, after so many in a row that were answered, or were not. The service allows 250 messages a day
 * and the commands need some of them, so an app that just stays open asks less and less often.
 */
fun pause(hellos: Int, answered: Boolean): Long =
    ((if (answered) 120_000L else 30_000L) shl hellos.coerceAtMost(5)).coerceAtMost(LONGEST_MS)

/** The line to the PC while the app is on the screen, and the state the screen shows. */
class Remote(app: Application) : AndroidViewModel(app) {
    private class Line(val relay: Relay, val channel: String, val box: Box) {
        suspend fun say(body: JSONObject) = relay.publish("$channel-u", box.seal(body))
    }

    private val memory = app.getSharedPreferences("pairing", Context.MODE_PRIVATE)
    private val now = MutableStateFlow(State(if (memory.contains("channel")) Stage.PAIRED else Stage.NEW))
    val state = now.asStateFlow()
    private var line: Line? = null
    private var code: Code? = null              // while pairing
    private var offer: JSONObject? = null
    private var talk: Job? = null
    private var heard = 0                       // hellos in a row that were answered
    private var missed = 0                      // and that were not

    /** The app came to the screen. */
    fun open() {
        val channel = memory.getString("channel", null)
        try {
            if (line == null && channel != null) line = Line(Relay(memory.getString("relay", null)!!), channel, Keys.box(channel))
        } catch (_: GeneralSecurityException) {
            return forget("This phone has lost its keys")
        }
        line?.let(::talk)
    }

    /** It left the screen: nothing runs in the background, and what it knew is old by the time it comes back. */
    fun close() {
        talk?.cancel()
        now.update { if (it.stage == Stage.PAIRED) State(Stage.PAIRED, ignored = it.ignored) else it }
    }

    fun again() {
        now.update { it.again() }
        line?.let(::talk)
    }

    fun turn(to: Int) = now.update { it.turned(to) }
    fun ask(command: Command) = now.update { it.copy(asking = command, note = "") }
    fun ignore(request: SignIn) = now.update { it.copy(ignored = request.id) }
    fun note(text: String) = now.update { it.copy(note = text) }

    /** No finger. The question whether to stop stays on the screen, a start or sign-in is off, and so is a pairing. */
    fun declined(why: String) =
        if (code != null) forget(why) else now.update { it.copy(asking = it.asking.takeIf { command -> command == Command.Stop }, note = why) }

    /** The owner opens or leaves the results. They should not be two minutes old when they open. */
    fun look(on: Boolean) {
        now.update { it.copy(looking = on) }
        val line = line ?: return
        if (on && SystemClock.elapsedRealtime() - now.value.heardAt > FRESH_MS) viewModelScope.launch {
            try {
                line.say(JSONObject().put("k", "hello"))
            } catch (_: IOException) {                          // the regular hello finds out what is wrong
            }
        }
    }

    // ---------------------------------------------------------------------------------------------------- the line
    private fun talk(line: Line) {
        talk?.cancel()
        heard = 0
        missed = 0
        talk = viewModelScope.launch {
            var pause = 2_000L
            while (true) {
                var greeting: Job? = null
                try {
                    line.relay.listen("${line.channel}-d").collect { text ->
                        if (text.isEmpty()) {
                            pause = 2_000
                            greeting?.cancel()
                            greeting = launch { greet(line) }
                        } else line.box.unseal(text)?.let(::hear)
                    }
                } catch (e: IOException) {
                    ensureActive()                              // hanging up looks like a broken line, too
                    offline(e)
                    if (e is Refused) pause = REFUSED_MS
                }
                greeting?.cancel()
                delay(pause)
                pause = (pause * 2).coerceAtMost(30_000)
            }
        }
    }

    private fun offline(why: IOException) = now.update {
        it.copy(reach = Reach.OFFLINE, note = if (why is Refused) "The message service is busy. Trying again in a minute" else "")
    }

    private suspend fun greet(line: Line) {
        while (true) {
            now.update { if (it.reach == Reach.OFFLINE) it.copy(reach = Reach.ASKING, note = "") else it }
            val asked = SystemClock.elapsedRealtime()
            val silent = pause(heard, answered = true)          // the PC sends news for that long
            try {
                line.say(offer ?: JSONObject().put("k", "hello").put("s", silent / 1000))
            } catch (e: IOException) {
                offline(e)
                delay(if (e is Refused) REFUSED_MS else ANSWER_MS)
                continue
            }
            delay(ANSWER_MS)
            if (now.value.heardAt >= asked || now.value.number != null) {
                heard++
                missed = 0
                delay(silent - ANSWER_MS)
            } else {
                now.update {
                    if (it.stage == Stage.PAIRING) it.copy(note = "Your PC does not answer. Is the code still on its screen?")
                    else it.copy(reach = Reach.SILENT)
                }
                heard = 0
                delay(pause(missed++, answered = false))
            }
        }
    }

    private fun hear(message: JSONObject) {
        val before = now.value
        if (message.optString("k") == "pair" && before.stage == Stage.PAIRING) return compare(message.optString("r"))
        now.update { it.heard(message, SystemClock.elapsedRealtime()) }
        when (now.value.stage) {
            before.stage -> return
            Stage.PAIRED -> {
                code?.let { memory.edit { putString("relay", it.relay).putString("channel", it.channel) } }
                code = null
                offer = null
            }
            else -> forget(now.value.note)
        }
    }

    // ---------------------------------------------------------------------------------------------------- commands
    /** The finger was on the sensor: sign what the screen asks and send it. */
    fun confirmed(signature: Signature) {
        val state = now.value
        val command = state.asking ?: return
        val line = line ?: return
        val time = state.pcTime(SystemClock.elapsedRealtime()) ?: return            // the PC has been heard, or nothing could be asked
        val number = ByteArray(12).also(SecureRandom()::nextBytes).b64()
        val order = envelope("do", command.payload(time, number), signature).put("n", number)
        now.update { it.copy(asking = null, note = "", sent = Sent(command, number)) }
        viewModelScope.launch {
            try {
                line.say(order)
                delay(ANSWER_MS * 2)
                now.update { it.unanswered(number) }
            } catch (e: IOException) {
                now.update { it.copy(sent = null) }
                offline(e)
                talk(line)                                      // tries again until the internet is back
            }
        }
    }

    private fun envelope(kind: String, payload: JSONObject, signature: Signature): JSONObject {
        val raw = payload.toString().toByteArray()
        signature.update(signed(raw))
        return JSONObject().put("k", kind).put("p", raw.b64()).put("s", signature.sign().b64())
    }

    // ---------------------------------------------------------------------------------------------------- pairing
    /** False when the scanned text is no code of a ZILLERS PC. */
    fun scanned(text: String?): Boolean {
        code = Code.read(text)
        if (code == null) note("That is not the code from ZILLERS")
        return code != null
    }

    /** The finger was on the sensor for the new key: offer its public half to the PC. */
    fun offer(signature: Signature) {
        val code = code ?: return
        val key = Keys.public.b64()
        offer = envelope("pair", JSONObject().put("v", 1).put("a", "pair").put("key", key).put("name", Build.MODEL), signature)
        memory.edit { clear() }
        Keys.keep(code)
        now.value = State(Stage.PAIRING)
        line = Line(Relay(code.relay), code.channel, Keys.box(code.channel)).also(::talk)
    }

    private fun compare(reveal: String) {
        val number = try { code?.number(Keys.public, reveal.unb64()) } catch (_: IllegalArgumentException) { null }
        if (number == null) forget("Another computer answered. Show a new code on your PC") else now.update { it.copy(number = number, note = "") }
    }

    fun forget(why: String = "") {
        talk?.cancel()
        memory.edit { clear() }
        Keys.forget()
        line = null
        code = null
        offer = null
        now.value = State(Stage.NEW, note = why)
    }
}
