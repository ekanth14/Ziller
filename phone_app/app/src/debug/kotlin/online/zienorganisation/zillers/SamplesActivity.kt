package online.zienorganisation.zillers

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONObject

/**
 * Only in test builds: shows the screen in any state, with made-up data. It is connected to nothing.
 * adb shell am start -n online.zienorganisation.zillers/.SamplesActivity --es show trading
 */
class SamplesActivity : ComponentActivity(), Actions {
    private var state by mutableStateOf(State(Stage.NEW))

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        show(intent)
        setContent { Screen(state, still = false, light = { 0f }, actions = this) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        show(intent)
    }

    private fun show(intent: Intent) = intent.getStringExtra("show")?.let { state = sample(it) } ?: Unit

    override fun turn(to: Int) { state = state.turned(to) }
    override fun confirm(command: Command) = Unit
    override fun ignore(request: SignIn) { state = state.copy(ignored = request.id) }
    override fun scan() = Unit
    override fun again() = Unit
    override fun look(on: Boolean) { state = state.copy(looking = on) }
}

private const val DONE = "+++++!++++++++++++++++++++!+++"
private const val TRADES = """[["STRK","PAPER",-2.07],["PENGU","TESTNET",-0.42],["ENA","PAPER",0.09],["HYPE","TESTNET",0.31],["SOL","TESTNET",1.18]]"""
private const val MORE = """[["STRK","PAPER",-2.07],["LTC","TESTNET",-1.31],["TAO","TESTNET",-0.88],["PENGU","TESTNET",-0.42],["INTCB","TESTNET",-0.2],
    ["TSLAB","TESTNET",null],["AVAX","TESTNET",0.07],["ENA","PAPER",0.09],["HYPE","TESTNET",0.31],["XAUT","TESTNET",0.64],["DOGE","PAPER",0.9],["SOL","TESTNET",1.18]]"""

private const val PNL = """{"cur":"INR","start":925851.27,"since":20790,"day":20811,"closed":{"PAPER":[1292.33,41,458.98,5],"TESTNET":[65.74,22,58.33,6]},
    "won":38,"open":-8.33,"days":[[412.5,6],[-188.2,9],[0,0],[1077.41,12],[-301.7,8],[-159.25,17],[517.31,11]]}"""
private const val BEGIN = """{"cur":"INR","start":925851.27,"since":20808,"day":20811,"closed":{"PAPER":[3292.33,13,3458.98,5],"TESTNET":[65.74,22,58.33,12]},
    "won":22,"open":-8.33,"days":[[0,0],[0,0],[0,0],[0,0],[0,1],[-159.25,17],[3517.31,17]]}"""
private const val WEEK = """{"cur":"INR","start":925851.27,"since":20790,"day":20811,"closed":{"PAPER":[-9120.5,88,-1210.4,9],"TESTNET":[2310.2,140,0,0]},
    "won":97,"open":412.9,"days":[[1830.2,22],[-2210.7,31],[640.1,12],[-88.4,3],[-3105.9,40],[2290.6,28],[-1210.4,9]]}"""
private const val SMALLEST = """{"cur":"USD","start":43.2,"since":20811,"day":20811,"closed":{"TESTNET":[0.63,12,0.63,12]},"won":9,"open":null,
    "days":[[0,0],[0,0],[0,0],[0,0],[0,0],[0,0],[0.63,12]]}"""
private const val LARGEST = """{"cur":"INR","start":92585127,"since":20400,"day":20811,"closed":{"PAPER":[-12345678.9,12345,-1234567.8,1234],
    "TESTNET":[2345678.9,2345,345678.9,234]},"won":10021,"open":-234567.8,
    "days":[[1234567,820],[-234567,120],[345678,300],[-1834567,900],[45678,90],[2345678,1500],[-888888,1468]]}"""
private const val NOTHING = """{"cur":"INR","start":4000,"since":20811,"day":20811,"closed":{},"won":0,"open":0,"days":[[0,0],[0,0],[0,0],[0,0],[0,0],[0,0],[0,0]]}"""

private fun sample(name: String): State {
    fun hears(on: String, mode: String? = null, marks: String = DONE, open: String = TRADES, more: String = "{}", ago: Long = 0): State {
        val rows = org.json.JSONArray(open)
        val m = JSONObject().put("k", "status").put("t", 1.0).put("on", on).put("mode", mode).put("coins", 71).put("marks", marks)
            .put("step", "News and market mood").put("open", rows).put("open_n", rows.length()).put("pnl", JSONObject(PNL))
        JSONObject(more).run { keys().forEach { m.put(it, get(it)) } }
        return State(Stage.PAIRED).heard(m, SystemClock.elapsedRealtime() - ago)
    }
    val request = """{"signin":{"id":"a","num":20}}"""
    return when (name) {
        "removed" -> State(Stage.NEW, note = "This phone was removed on the PC")
        "number" -> State(Stage.PAIRING, number = "187725")
        "connecting" -> State(Stage.PAIRED)
        "offline" -> State(Stage.PAIRED, Reach.OFFLINE)
        "silent" -> State(Stage.PAIRED, Reach.SILENT, note = "ZILLERS may not have started")
        "closed" -> hears("closed", marks = "", open = MORE)
        "closednone" -> hears("closed", marks = "", open = "[]", more = """{"pnl":null}""")
        "accountclosed" -> hears("closed", marks = "", open = MORE).copy(looking = true)
        "off" -> hears("off", marks = "")
        "confirm" -> hears("off", marks = "").turned(1)
        "refused" -> hears("off", marks = "++++++++x.....................", more = """{"why":"Ollama is not running and could not be started. Start it on the PC"}""")
        "starting" -> hears("checks", "TESTNET", "+++++!+++++++>................")
        "trading" -> hears("trading", "TESTNET")
        "paper" -> hears("trading", "PAPER")
        "waiting" -> hears("waiting", "PAPER", more = """{"why":"No coin fits right now. The scanner looks again every 15 minutes"}""")
        "halted" -> hears("trading", "TESTNET", more = """{"halt":true,"why":"Exchange protection mismatch. Resume it on the PC with your password"}""")
        "stop" -> hears("trading", "TESTNET").turned(0)
        "stopmany" -> hears("trading", "TESTNET", open = MORE).turned(0)
        "stoppaper" -> hears("trading", "PAPER").turned(0)
        "selling" -> hears("stopping", "TESTNET", marks = "")
        "stopnone" -> hears("trading", "TESTNET", open = "[]").turned(0)
        "signin" -> hears("trading", "TESTNET", more = request)
        "account" -> hears("trading", "TESTNET").copy(looking = true)
        "accountlong" -> hears("trading", "TESTNET", open = MORE).copy(looking = true)
        "old" -> hears("trading", "TESTNET", ago = 840_000)
        "accountold" -> hears("trading", "TESTNET", open = MORE, ago = 840_000).copy(looking = true)
        "begin" -> hears("trading", "TESTNET", open = MORE, more = """{"pnl":$BEGIN}""").copy(looking = true)
        "week" -> hears("trading", "PAPER", more = """{"pnl":$WEEK}""").copy(looking = true)
        "weekmain" -> hears("trading", "PAPER", more = """{"pnl":$WEEK}""")
        "smallest" -> hears("trading", "TESTNET", open = """[["SOL","TESTNET",null]]""", more = """{"pnl":$SMALLEST}""").copy(looking = true)
        "smallestmain" -> hears("trading", "TESTNET", open = """[["SOL","TESTNET",null]]""", more = """{"pnl":$SMALLEST}""")
        "largest" -> hears("off", open = MORE, more = """{"pnl":$LARGEST}""").copy(looking = true)
        "largestmain" -> hears("off", open = MORE, more = """{"pnl":$LARGEST}""")
        "nothing" -> hears("waiting", "PAPER", open = "[]", more = """{"pnl":$NOTHING}""").copy(looking = true)
        "nothingmain" -> hears("waiting", "PAPER", open = "[]", more = """{"why":"No coin fits right now","pnl":$NOTHING}""")
        else -> State(Stage.NEW)
    }
}
