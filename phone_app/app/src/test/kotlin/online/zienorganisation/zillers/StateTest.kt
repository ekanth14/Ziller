package online.zienorganisation.zillers

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class StateTest {
    private val paired = State(Stage.PAIRED)
    private val halt = "Emergency halt is on. Resume it on the PC with your password"
    private var clock = 1000.0

    private fun State.hears(json: String) = heard(JSONObject(json).put("t", clock++), 0)
    private fun State.said() = words().run { (listOf(title) + lines + turn).filter { it.isNotEmpty() }.joinToString(" / ") }

    /** As PhoneControl.state() on the PC writes it, with `more` on top. */
    private fun status(on: String, mode: String? = null, more: String = "{}"): String {
        val m = JSONObject("""{"k":"status","halt":false,"coins":66,"marks":"++!+++++++>...................","step":"Scanner","why":"",
            "open":[["STRK","PAPER",-2.07],["PENGU","TESTNET",-0.42],["SOL","TESTNET",null]],"open_n":3,"signin":null,"last":null}""")
        m.put("on", on).put("mode", mode ?: JSONObject.NULL)
        JSONObject(more).run { keys().forEach { m.put(it, get(it)) } }
        return m.toString()
    }

    @Test fun `it understands a full status`() {
        val s = paired.hears(status("trading", "TESTNET")).status!!
        assertEquals(On.TRADING, s.on)
        assertEquals(Mode.TESTNET, s.mode)
        assertEquals(66, s.coins)
        assertEquals(listOf(Trade("STRK", Mode.PAPER, -2.07), Trade("PENGU", Mode.TESTNET, -0.42), Trade("SOL", Mode.TESTNET, null)), s.trades)
        assertEquals(3, s.tradeCount)
        assertNull(s.signIn)
    }

    @Test fun `a short status is enough`() {
        val s = paired.hears("""{"k":"status","on":"closed","last":null}""")
        assertEquals(Reach.HEARD, s.reach)
        assertEquals("Off / PC on, ZILLERS closed / Turn the wheel to start", s.said())
        assertNull(s.status!!.trades)                                                  // not known, which is not "none"
    }

    @Test fun `a closed ZILLERS says how many trades it left open`() {
        fun said(more: String) = paired.hears("""{"k":"status","on":"closed",$more}""").said()
        assertEquals("Off / ZILLERS closed with 9 open trades / Turn the wheel to start", said(""""open":[["DOGE","PAPER",-0.9]],"open_n":9"""))
        assertEquals("Off / ZILLERS closed with 1 open trade / Turn the wheel to start", said(""""open":[["DOGE","PAPER",-0.9]]"""))
        assertEquals("Off / PC on, ZILLERS closed / Turn the wheel to start", said(""""open":[]"""))
    }

    @Test fun `unknown and older messages change nothing`() {
        val now = paired.hears(status("off"))
        assertSame(now, now.hears("""{"k":"news"}"""))
        assertSame(now, now.hears(status("sleeping")))
        assertSame(now, now.heard(JSONObject(status("trading", "PAPER")).put("t", 900.0), 0))        // recorded earlier, sent again
        assertSame(now, now.heard(JSONObject(status("trading", "PAPER")), 0))                        // without a time
    }

    @Test fun `it keeps the time of the PC, whatever the phone's own clock says`() {
        val heard = paired.heard(JSONObject(status("off")).put("t", 1000.9), 5_000)
        assertEquals(1004L, heard.pcTime(8_500))
        assertNull(paired.pcTime(8_500))
    }

    // ---------------------------------------------------------------------------------------------------- commands
    @Test fun `the answer to a command ends the wait`() {
        val sent = paired.hears(status("off")).copy(sent = Sent(Command.Start(Mode.PAPER), "n1"))
        assertEquals("Starting / Asking your PC", sent.said())
        assertNotNull(sent.hears(status("off", more = """{"last":{"n":"older","ok":true,"why":""}}""")).sent)
        val done = sent.hears(status("checks", "PAPER", """{"last":{"n":"n1","ok":true,"why":"Starting"}}"""))
        assertNull(done.sent)
        assertEquals("", done.note)
    }

    @Test fun `a refusal is shown with its reason until something changes`() {
        val sent = paired.hears(status("off")).copy(sent = Sent(Command.Start(Mode.PAPER), "n1"))
        val answer = """{"last":{"n":"n1","ok":false,"why":"The command is too old"}}"""
        val refused = sent.hears(status("off", more = answer))
        assertNull(refused.sent)
        assertEquals("Off / The command is too old / Turn the wheel to start", refused.said())
        assertEquals("The command is too old", refused.hears(status("off", more = answer)).note)
        assertEquals("", refused.hears(status("trading", "PAPER", answer)).note)
        assertEquals("", refused.turned(1).note)
    }

    @Test fun `it says when the PC is signed in`() {
        val request = SignIn("id1", 74)
        val asked = paired.hears(status("off", more = """{"signin":{"id":"id1","num":74}}"""))
        assertEquals("74 / Does your PC show this number? / Only then sign in with your fingerprint", asked.said())
        val sent = asked.copy(sent = Sent(Command.Approve(request), "n2"))
        assertEquals("Sign in / Asking your PC", sent.said())
        val done = sent.hears(status("off", more = """{"last":{"n":"n2","ok":true,"why":"Signed in on the PC"}}"""))
        assertEquals("Off / Signed in on the PC / Turn the wheel to start", done.said())
    }

    @Test fun `a refused sign-in says why, also while the question is still there`() {
        val signin = """"signin":{"id":"id1","num":74}"""
        val asked = paired.hears(status("off", more = "{$signin}"))
        val refused = asked.copy(sent = Sent(Command.Approve(asked.request!!), "n1"))
            .hears(status("off", more = """{$signin,"last":{"n":"n1","ok":false,"why":"The command is too old"}}"""))
        assertEquals("74 / The command is too old / Does your PC show this number? / Only then sign in with your fingerprint", refused.said())
        assertEquals("31 / Does your PC show this number? / Only then sign in with your fingerprint",
            refused.hears(status("off", more = """{"signin":{"id":"id2","num":31}}""")).said())
    }

    @Test fun `a sign-in request can be put aside`() {
        val more = """{"signin":{"id":"id1","num":74}}"""
        val aside = paired.hears(status("off", more = more)).copy(ignored = "id1")
        assertNull(aside.request)
        assertNull(aside.hears(status("off", more = more)).request)
        assertEquals(SignIn("id2", 31), aside.hears(status("off", more = """{"signin":{"id":"id2","num":31}}""")).request)
    }

    @Test fun `a sign-in request that has ended is not asked any longer`() {
        val asked = paired.hears(status("off", more = """{"signin":{"id":"id1","num":74}}""")).copy(asking = Command.Approve(SignIn("id1", 74)))
        assertNull(asked.hears(status("off")).asking)
        assertNull(asked.hears(status("off", more = """{"signin":{"id":"id2","num":31}}""")).asking)
        assertNotNull(asked.hears(status("off", more = """{"signin":{"id":"id1","num":74}}""")).asking)
        assertNotNull(paired.hears(status("off")).copy(asking = Command.Start(Mode.PAPER)).hears(status("off")).asking)
    }

    // ---------------------------------------------------------------------------------------------------- the wheel
    @Test fun `the wheel stands where ZILLERS is`() {
        assertEquals(0, paired.position)
        assertEquals(0, paired.hears(status("off")).position)
        assertEquals(0, paired.hears(status("stopping", "PAPER")).position)
        assertEquals(1, paired.hears(status("checks", "PAPER")).position)
        assertEquals(2, paired.hears(status("trading", "TESTNET")).position)
        assertEquals(2, paired.hears(status("waiting", "TESTNET")).position)
        assertEquals(2, paired.hears("""{"k":"status","on":"opening","mode":"TESTNET","last":null}""").position)
    }

    @Test fun `it follows a command until the PC has answered`() {
        val off = paired.hears(status("off"))
        assertEquals(2, off.copy(asking = Command.Start(Mode.TESTNET)).position)
        assertEquals(1, off.copy(sent = Sent(Command.Start(Mode.PAPER), "n")).position)
        val trading = paired.hears(status("trading", "TESTNET"))
        assertEquals(0, trading.copy(asking = Command.Stop).position)
        assertEquals(2, trading.copy(asking = Command.Approve(SignIn("i", 1))).position)
    }

    @Test fun `turning it asks for the right command`() {
        val off = paired.hears(status("off"))
        assertEquals(Command.Start(Mode.PAPER), off.turned(1).asking)
        assertEquals("Fingerprint / Confirm the start on testnet / Touch the sensor", off.turned(2).said())
        assertSame(off, off.turned(0))
        val trading = paired.hears(status("trading", "TESTNET"))
        assertEquals(Command.Stop, trading.turned(0).asking)
        assertSame(trading, trading.turned(2))
        assertEquals("Turn to Off first", trading.turned(1).run { assertNull(asking); note })
        assertEquals(Command.Stop, paired.hears(status("checks", "PAPER")).turned(0).asking)
        assertEquals(Command.Start(Mode.PAPER), paired.hears("""{"k":"status","on":"closed"}""").turned(1).asking)
    }

    @Test fun `the wheel is free once the PC has said how things are`() {
        val off = paired.hears(status("off"))
        assertTrue(off.free)
        assertFalse(paired.free)
        assertFalse(paired.copy(reach = Reach.HEARD).free)                              // paired just now, no status yet
        assertTrue(paired.copy(reach = Reach.HEARD).searching)
        assertFalse(off.copy(reach = Reach.SILENT).free)
        assertFalse(off.copy(asking = Command.Stop).free)
        assertFalse(paired.hears(status("off", more = """{"signin":{"id":"id1","num":74}}""")).free)
    }

    @Test fun `without an answer it says what may be the case now`() {
        val trading = paired.hears(status("trading", "PAPER"))
        val stop = trading.copy(sent = Sent(Command.Stop, "n1"))
        assertEquals("No answer / ZILLERS may still be running / Is your PC on and signed in to Windows?", stop.unanswered("n1").said())
        assertEquals(1, stop.unanswered("n1").position)
        assertEquals("No answer / ZILLERS may not have started / Is your PC on and signed in to Windows?",
            paired.hears(status("off")).copy(sent = Sent(Command.Start(Mode.PAPER), "n1")).unanswered("n1").said())
        assertSame(trading, trading.unanswered("n1"))                                  // it was answered in the meantime
        val opening = paired.hears("""{"k":"status","on":"opening","mode":"PAPER"}""").copy(sent = Sent(Command.Start(Mode.PAPER), "n1"))
        assertSame(opening, opening.unanswered("n1"))                                  // the PC is still opening ZILLERS and will say how it went
    }

    @Test fun `asking again forgets what was never answered`() {
        val lost = paired.hears(status("off")).copy(reach = Reach.SILENT, sent = Sent(Command.Start(Mode.PAPER), "n1"), note = "Your PC did not answer")
        assertEquals("Connecting / Asking your PC", lost.again().said())
        assertEquals("Off / 3 trades are still open / Turn the wheel to start", lost.again().hears(status("off")).said())
    }

    @Test fun `it does nothing without the PC, during a halt or while a command is on its way`() {
        assertNull(paired.turned(1).asking)
        assertNull(paired.hears(status("off")).copy(reach = Reach.SILENT).turned(1).asking)
        assertNull(paired.hears(status("off")).copy(sent = Sent(Command.Start(Mode.PAPER), "n")).turned(2).asking)
        val halted = paired.hears(status("off", more = """{"halt":true,"why":"$halt"}"""))
        assertNull(halted.turned(1).asking)
        assertEquals("Halted / $halt", halted.said())
    }

    @Test fun `a halted ZILLERS can still be stopped`() {
        val halted = paired.hears(status("trading", "PAPER", """{"halt":true,"why":"$halt"}"""))
        assertEquals("Halted / $halt / Turn back to Off to stop", halted.said())
        assertEquals(Command.Stop, halted.turned(0).asking)
    }

    @Test fun `turning back takes the question away`() {
        assertNull(paired.hears(status("trading", "TESTNET")).turned(0).turned(2).asking)
        assertNull(paired.hears(status("off")).turned(1).turned(0).asking)
    }

    // ---------------------------------------------------------------------------------------------------- the words
    @Test fun `it says how ZILLERS stands`() {
        fun said(on: String, mode: String? = null, more: String = "{}") = paired.hears(status(on, mode, more)).said()
        assertEquals("Off / 3 trades are still open / Turn the wheel to start", said("off"))
        assertEquals("Off / 1 trade is still open / Turn the wheel to start", said("off", more = """{"open":[["A","PAPER",1.0]],"open_n":1}"""))
        assertEquals("Off / PC on, ZILLERS open / Turn the wheel to start", said("off", more = """{"open":[],"open_n":0}"""))
        assertEquals("Not started / Ollama: not running / Turn the wheel to try again", said("off", more = """{"why":"Ollama: not running"}"""))
        assertEquals("Starting / 10 of 30 checks done / Scanner / Turn back to Off to stop", said("checks", "PAPER"))
        assertEquals("Stopping / The check that is running ends first", said("stopping", "PAPER"))
        assertEquals("Stopping / Selling your open trades", said("stopping", "PAPER", """{"marks":""}"""))
        assertEquals("Waiting / No coin fits right now / Turn back to Off to stop", said("waiting", "PAPER", """{"why":"No coin fits right now"}"""))
        assertEquals("Trading / No new buys: paused / Turn back to Off to stop", said("trading", "PAPER", """{"why":"No new buys: paused"}"""))
        assertEquals("Starting / Opening ZILLERS on your PC", paired.hears("""{"k":"status","on":"opening","mode":"PAPER"}""").said())
    }

    @Test fun `it names the trades nobody watches`() {
        assertEquals("Trading / On testnet, 66 coins, 2 open trades / 1 paper trade has no protection now / Turn back to Off to stop",
            paired.hears(status("trading", "TESTNET")).said())
        assertEquals("Trading / On paper, 66 coins, 1 open trade / 2 testnet trades have only a stop-loss / Turn back to Off to stop",
            paired.hears(status("trading", "PAPER")).said())
        assertEquals("Trading / On paper, 66 coins / Turn back to Off to stop", paired.hears(status("trading", "PAPER", """{"open":null,"open_n":null}""")).said())
    }

    @Test fun `what turning does stands at the wheel, and only while it can be turned`() {
        val off = paired.hears(status("off"))
        val trading = paired.hears(status("trading", "PAPER"))
        assertEquals("Turn the wheel to start", off.words().turn)
        assertEquals("Turn back to Off to stop", trading.words().turn)
        val fixed = listOf(State(Stage.NEW), State(Stage.PAIRING, number = "123456"), paired, State(Stage.PAIRED, Reach.SILENT), trading.turned(0),
            paired.hears(status("off", more = """{"signin":{"id":"a","num":40}}""")))
        for (state in fixed) {
            assertFalse(state.free)
            assertEquals("", state.words().turn)
        }
    }

    @Test fun `a message service that refuses is not a missing internet`() {
        assertEquals("No connection / The message service is busy", State(Stage.PAIRED, Reach.OFFLINE, note = "The message service is busy").said())
    }

    @Test fun `it says when nobody answers`() {
        assertEquals("Connecting / Asking your PC", paired.said())
        assertEquals("No answer / Is your PC on and signed in to Windows?", paired.copy(reach = Reach.SILENT).said())
        assertEquals("No internet / This phone is offline", paired.copy(reach = Reach.OFFLINE).said())
    }

    @Test fun `an app that stays open leaves enough messages for the commands`() {
        fun hellos(answered: Boolean) = generateSequence(0L to 0) { (time, n) -> time + pause(n, answered) to n + 1 }
            .takeWhile { it.first < 24 * 3_600_000L }.count()
        val answered = 2 * hellos(answered = true)
        assertTrue("$answered of 250 messages in a day", answered <= 200)
        val alone = hellos(answered = false)
        assertTrue("$alone of 250 while the PC is off", alone <= 200)
        assertEquals("while its owner has just opened it", 120_000L, pause(0, answered = true))
        assertEquals("a PC that does not answer is soon asked again", 30_000L, pause(0, answered = false))
        for (n in 0..100) for (a in listOf(true, false)) assertTrue(pause(n, a) in 30_000L..900_000L)
    }

    @Test fun `it says how old its numbers are once they are`() {
        val s = paired.heard(JSONObject(status("trading", "TESTNET")).put("t", clock++), 5_000)
        assertNull("two minutes are nothing", s.age(5_000 + 130_000))
        assertEquals(840_000L, s.age(5_000 + 840_000))
        assertNull("just heard again", s.heard(JSONObject(status("trading", "TESTNET")).put("t", clock++), 845_000).age(845_000))
        assertNull("the title says it", s.copy(reach = Reach.SILENT).age(900_000))
        assertNull(paired.age(900_000))
        assertNull(State(Stage.NEW).age(900_000))
    }

    @Test fun `stopping is explained with what it sells`() {
        val question = paired.hears(status("trading", "TESTNET")).turned(0)
        assertEquals("Stop?", question.words().title)
        val all = "Everything is sold for USDT at the current price, also at a loss."
        assertEquals(listOf(all), question.words().lines)
        fun after(mode: String, more: String = "{}") = paired.hears(status("trading", mode, more)).turned(0).words().lines
        assertEquals(listOf("No trades are open."), after("TESTNET", """{"open":[],"open_n":0}"""))
        assertEquals(listOf("The open trades can't be read right now.", all), after("TESTNET", """{"open":null,"open_n":null}"""))
        assertEquals(listOf("140 trades are open. These are the worst.", all), after("TESTNET", """{"open":[["A","PAPER",-1.0]],"open_n":140}"""))
        val paper = "Paper trades are sold at the current price, also at a loss."
        assertEquals(listOf(paper, "2 testnet trades stay open with their stop-loss. Only a Testnet run can sell them."), after("PAPER"))
        assertEquals(listOf(paper), after("PAPER", """{"open":[["A","PAPER",1.0]],"open_n":1}"""))
        assertEquals(listOf("1 testnet trade stays open with its stop-loss. Only a Testnet run can sell it."),
            after("PAPER", """{"open":[["A","TESTNET",1.0]],"open_n":1}"""))
        assertEquals(listOf("The open trades can't be read right now.", paper, "Testnet trades stay open with their stop-loss. Only a Testnet run can sell them."),
            after("PAPER", """{"open":null,"open_n":null}"""))
    }

    @Test fun `the button says sell only when something is sold`() {
        fun button(on: String, mode: String, more: String = "{}") = paired.hears(status(on, mode, more)).status!!.stopButton()
        val testnet = """{"open":[["A","TESTNET",1.0]],"open_n":1}"""
        assertEquals("Sell and stop", button("trading", "TESTNET"))
        assertEquals("Sell and stop", button("trading", "TESTNET", """{"open":null,"open_n":null}"""))
        assertEquals("Sell and stop", button("trading", "PAPER"))
        assertEquals("Sell and stop", button("trading", "TESTNET", testnet))
        assertEquals("Stop trading", button("trading", "PAPER", testnet))
        assertEquals("Stop trading", button("trading", "TESTNET", """{"open":[],"open_n":0}"""))
        assertEquals("Stop", button("waiting", "PAPER"))
    }

    @Test fun `without a running fleet nothing is sold and it says so`() {
        val question = paired.hears(status("waiting", "TESTNET")).turned(0)
        assertEquals(listOf("Nothing sells at its target while ZILLERS is off.", "2 testnet trades keep their stop-loss at the exchange.",
            "1 paper trade has no protection until Paper runs again."), question.words().lines)
        fun after(more: String) = paired.hears(status("waiting", "PAPER", more)).turned(0).words().lines
        assertEquals(listOf("No trades are open."), after("""{"open":[],"open_n":0}"""))
        val rules = listOf("Nothing sells at its target while ZILLERS is off.", "Testnet trades keep their stop-loss at the exchange.",
            "Paper trades have no protection until Paper runs again.")
        assertEquals(listOf("The open trades can't be read right now.") + rules, after("""{"open":null,"open_n":null}"""))
        assertEquals(listOf("140 trades are open. These are the worst.") + rules, after("""{"open":[["A","PAPER",-1.0]],"open_n":140}"""))
    }

    // ---------------------------------------------------------------------------------------------------- pairing
    @Test fun `pairing ends only after the six digits`() {
        val scanned = State(Stage.PAIRING)
        assertEquals("Pairing / Asking your PC", scanned.said())
        assertSame(scanned, scanned.hears("""{"k":"paired"}"""))                          // nobody has compared anything yet
        val digits = scanned.copy(number = "048213")
        assertEquals("048 213 / Does your PC show the same number? / Then confirm it there", digits.said())
        val done = digits.hears("""{"k":"paired"}""")
        assertEquals(Stage.PAIRED, done.stage)
        assertEquals(Reach.HEARD, done.reach)
        assertNull(done.number)
    }

    @Test fun `a removed phone starts again`() {
        val how = "Open the System page in ZILLERS on your PC, press Pair phone and scan the code"
        assertEquals("Not paired / $how", State(Stage.NEW).said())
        val removed = paired.hears(status("off")).hears("""{"k":"gone"}""")
        assertEquals(State(Stage.NEW, note = "This phone was removed on the PC"), removed)
        assertEquals("Not paired / This phone was removed on the PC / $how", removed.said())
        assertEquals("The code is too old", State(Stage.PAIRING).hears("""{"k":"gone","why":"The code is too old"}""").note)
        assertEquals("Pairing was cancelled on the PC", State(Stage.PAIRING, number = "048213").hears("""{"k":"gone"}""").note)
    }
}
