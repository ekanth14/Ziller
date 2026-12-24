package online.zienorganisation.zillers

import java.io.File
import java.time.LocalDate
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The results of the account, from the same example as tests/test_phone_pnl.py on the PC side. It was made there. */
class ResultsTest {
    private val shared = JSONObject(File("src/test/resources/vectors.json").readText()).getJSONObject("pnl").toString()
    private var clock = 1000.0

    /** The example with `more` on top. */
    private fun results(more: String = "{}"): Results {
        val m = JSONObject(shared)
        JSONObject(more).run { keys().forEach { m.put(it, get(it)) } }
        return Results.read(m)!!
    }

    private fun State.hears(on: String, more: String = "{}"): State {
        val m = JSONObject().put("k", "status").put("t", clock++).put("on", on).put("mode", "TESTNET").put("coins", 66)
            .put("open", org.json.JSONArray("""[["DOGE","PAPER",-0.9]]""")).put("open_n", 1).put("pnl", JSONObject(shared))
        JSONObject(more).run { keys().forEach { m.put(it, get(it)) } }
        return heard(m, 0)
    }

    private val trading get() = State(Stage.PAIRED).hears("trading")

    // ---------------------------------------------------------------------------------------------------- the numbers
    @Test fun `it reads what the PC sends`() {
        val r = results()
        assertEquals(mapOf(Mode.PAPER to Closed(3200.4, 3), Mode.TESTNET to Closed(62.1, 3)), r.all)
        assertEquals(mapOf(Mode.PAPER to Closed(3362.4, 2), Mode.TESTNET to Closed(54.9, 2)), r.today)
        assertEquals(listOf(0, 0, 0, 0, 0, 2, 4), r.days.map { it.trades })
        assertEquals(LocalDate.of(2026, 12, 13), r.date)
        assertEquals(3254.4, r.net, 0.001)
    }

    @Test fun `what it cannot read is not shown`() {
        assertNull(Results.read(JSONObject("{}")))
        assertNull(Results.read(JSONObject(shared).put("days", org.json.JSONArray())))
        assertNull(State(Stage.PAIRED).hears("trading", """{"pnl":null}""").results)
        assertNotNull(trading.results)
    }

    @Test fun `amounts are written as on the PC`() {
        fun large(amount: Double, cur: String = "INR") = results("""{"cur":"$cur","open":5000}""").money(amount)
        fun small(amount: Double, cur: String = "INR") =
            results("""{"cur":"$cur","open":0,"closed":{"TESTNET":[62.1,3,54.9,2]},"days":[[54.9,2]]}""").money(amount)
        assertEquals(listOf("+₹12,34,568", "−₹12,346", "+₹1,000", "+₹66", "₹0", "₹0"),
            listOf(1234567.89, -12345.6, 1000.0, 65.7, 0.3, 0.0).map { large(it) })
        assertEquals(listOf("+₹999.99", "−₹58.10", "₹0", "₹0"), listOf(999.99, -58.1, -0.004, 0.0).map { small(it) })
        assertEquals("+$1,234,568", large(1234567.89, "USD"))
        assertEquals("−$36.27", small(-36.27, "USD"))
    }

    // ---------------------------------------------------------------------------------------------------- the words
    @Test fun `it says how the account stands`() {
        assertEquals(Words("+₹3,254", "+0.36% since 10 December", "4 of 6 trades won"), results().words())
        assertEquals("−0.40% since 30 December 2025", results("""{"closed":{"PAPER":[-3591.9,3,0,0]},"since":20452}""").words().lines[0])
        assertEquals("an account that began with nothing has no percentage", Words("+₹3,254", "4 of 6 trades won"), results("""{"start":0}""").words())
        assertEquals(Words("₹0", "No trades closed yet"), results("""{"closed":{},"won":0,"open":0,"since":null,"days":[[0,0],[0,0]]}""").words())
    }

    @Test fun `it says when the open trades are not in the sum`() {
        val unknown = results("""{"open":null}""")
        assertEquals("+₹3,263", unknown.words().title)
        assertEquals("Without the open trades, because a price is missing", unknown.words().lines.last())
        assertEquals("no price", unknown.parts(1).last().amount)
    }

    @Test fun `the amount of today says what it is made of`() {
        fun made(closed: String) = results("""{"closed":$closed}""").made
        assertEquals("closed today, paper and testnet", results().made)
        assertEquals("closed today on testnet", made("""{"PAPER":[3200.4,3,0,0],"TESTNET":[62.1,3,54.9,2]}"""))
        assertEquals("closed today on paper", made("""{"PAPER":[-2000,3,-2000,1]}"""))
        assertEquals("no trades closed today", made("""{"PAPER":[3200.4,3,0,0]}"""))
        assertEquals("no trades closed today", made("{}"))
    }

    @Test fun `the amount of today is the one of its bar`() {
        assertEquals("+₹3,417", results().run { money(ofToday) })
        // the PC rounds every sum to paise on its own: 0.254 and 1234.244 are 0.25 and 1234.24, but together 1234.50
        val r = results("""{"closed":{"PAPER":[0.25,1,0.25,1],"TESTNET":[1234.24,1,1234.24,1]},"days":[[0,0],[1234.5,2]]}""")
        assertEquals(r.money(r.days.last().sum), r.money(r.ofToday))
    }

    @Test fun `the parts add up to the result`() {
        assertEquals(listOf(Part("Paper", "3 closed", "+₹3,200"), Part("Testnet", "3 closed", "+₹62"), Part("Still open", "1 trade", "−₹8")),
            results().parts(1))
        assertEquals(listOf("Testnet"), results("""{"closed":{"TESTNET":[62.1,3,54.9,2]},"open":0}""").parts(0).map { it.name })
        assertEquals("Still open", results().parts(null).last().run { assertEquals("", trades); name })
    }

    @Test fun `each day has a name and its number of trades`() {
        val r = results()
        assertEquals("Today, 4 trades", r.day(6))
        assertEquals("Yesterday, 2 trades", r.day(5))
        assertEquals("Friday, no trades", r.day(4))
        assertEquals("Monday, 1 trade", results("""{"days":[[5,1],[0,0],[0,0],[0,0],[0,0],[0,0],[0,0]]}""").day(0))
        assertEquals(listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), (0..6).map(r::weekday))
    }

    // ---------------------------------------------------------------------------------------------------- the bars
    @Test fun `gains go up and losses down from one line, all to the same scale`() {
        fun bars(vararg sums: Double) = bars(sums.map { Closed(it, 1) })
        assertEquals(0.75f to listOf(0f, 1f, .75f, .5f), bars(30.0, -10.0, 0.0, 10.0))
        assertEquals("only gains: the line is below", 1f to listOf(.5f, 0f), bars(5.0, 10.0))
        assertEquals("only losses: the line is above", 0f to listOf(.5f, 1f), bars(-5.0, -10.0))
        assertEquals("nothing yet", 1f to listOf(1f, 1f), bars(0.0, 0.0))
    }

    @Test fun `days are only compared when there is something to compare`() {
        assertEquals(2, results().active)
        assertEquals(0, results("""{"days":[[0,0],[0,0]]}""").active)
        assertEquals("a day whose trades came out even counts", 1, results("""{"days":[[0,1],[0,0]]}""").active)
    }

    // ---------------------------------------------------------------------------------------------------- when they are shown
    @Test fun `they are there whenever nothing else is under way, also while ZILLERS is closed`() {
        val paired = State(Stage.PAIRED)
        for (on in listOf("off", "trading", "waiting", "closed")) assertNotNull(on, paired.hears(on).results)
        for (on in listOf("opening", "checks", "stopping")) assertNull(on, paired.hears(on).results)
        assertNotNull(paired.hears("trading", """{"halt":true}""").results)
        assertNull(paired.results)
        assertNull(paired.hears("off").turned(1).results)
        assertNull(trading.copy(sent = Sent(Command.Stop, "n")).results)
        assertNull(trading.copy(reach = Reach.SILENT).results)
        assertNull(paired.hears("trading", """{"signin":{"id":"a","num":20}}""").results)
    }

    @Test fun `they have the screen to themselves until the owner goes back`() {
        assertTrue(trading.free)
        val looking = trading.copy(looking = true)
        assertEquals("+₹3,254", looking.words().title)
        assertFalse("the wheel waits", looking.free)
        assertEquals("the wheel still stands where ZILLERS is", 2, looking.position)
        assertEquals("+₹3,254", looking.hears("trading").words().title)
        assertEquals("Trading", looking.copy(looking = false).words().title)
    }

    @Test fun `a sign-in goes first, then they come back`() {
        val asked = trading.copy(looking = true).hears("trading", """{"signin":{"id":"a","num":20}}""")
        assertEquals("20", asked.words().title)
        assertEquals("+₹3,254", asked.hears("trading").words().title)
        assertEquals("No answer", trading.copy(looking = true, reach = Reach.SILENT).words().title)
    }

    @Test fun `they stay when ZILLERS closes`() {
        val looking = trading.copy(looking = true)
        assertEquals("+₹3,254", looking.hears("closed").words().title)
        assertEquals("Off", looking.hears("closed", """{"pnl":null}""").words().title)
    }

    /** While it is closed, the exchange may sell one at its stop-loss, and nobody here knows. */
    @Test fun `trades of a closed ZILLERS are the ones it left open`() {
        assertEquals(Part("Left open", "9 trades", "−₹8"), results().parts(9, left = true).last())
        assertEquals("Still open", results().parts(9).last().name)
    }

    @Test fun `they do not come back by themselves after a start or a stop`() {
        for (on in listOf("opening", "checks", "stopping")) {
            val then = trading.copy(looking = true).hears(on)
            assertFalse(on, then.looking)
            assertEquals("Trading", then.hears("trading").words().title)
        }
    }
}
