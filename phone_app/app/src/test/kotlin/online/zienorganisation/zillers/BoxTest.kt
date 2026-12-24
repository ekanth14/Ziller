package online.zienorganisation.zillers

import java.io.File
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The same test messages as tests/test_phone_link.py on the PC side. They were made there. */
class BoxTest {
    private val v = JSONObject(File("src/test/resources/vectors.json").readText())
    private fun s(name: String) = v.getString(name)
    private val code = Code.read("zillers://pair?r=https%3A%2F%2Fntfy.sh&c=${s("channel")}&k=${s("secret")}&p=${s("commitment")}")!!
    private val box = Box(code.key("up"), code.key("down"), code.channel)

    /** Same names and values, whatever the order. Numbers count by their value. */
    private fun plain(x: Any?): Any? = when (x) {
        is JSONObject -> x.keys().asSequence().associateWith { plain(x.get(it)) }
        is JSONArray -> (0 until x.length()).map { plain(x.get(it)) }
        is Number -> x.toDouble()
        else -> x
    }

    private fun JSONObject.toMap() = keys().asSequence().associateWith { k -> get(k).let { if (it is Number) it.toLong() else it } }

    private fun assertSays(expected: JSONObject, actual: JSONObject?) = assertEquals(plain(expected), plain(actual))

    /** What the PC does with a text from the phone. */
    private fun onThePc(text: String): JSONObject {
        val raw = text.unb64()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, code.key("up"), GCMParameterSpec(128, raw, 1, 12))
        cipher.updateAAD("zillers-phone 1|up|${s("channel")}".toByteArray())
        return JSONObject(String(cipher.doFinal(raw, 13, raw.size - 13)))
    }

    @Test fun `both ends make the same keys from the code`() {
        assertEquals(s("up_key"), code.key("up").encoded.b64())
        assertEquals(s("down_key"), code.key("down").encoded.b64())
    }

    @Test fun `the phone reads what the PC sealed`() {
        assertSays(v.getJSONObject("down_body"), box.unseal(s("down_text")))
    }

    @Test fun `the PC reads what the phone sealed`() {
        assertSays(v.getJSONObject("up_body"), onThePc(s("up_text")))
        val body = JSONObject().put("k", "do").put("note", "Größe ✓")
        assertSays(body, onThePc(box.seal(body)))
    }

    @Test fun `every message is sealed differently`() {
        val body = JSONObject().put("k", "hello")
        assertFalse(box.seal(body) == box.seal(body))
    }

    @Test fun `changed, foreign and unreadable messages do not count`() {
        val text = s("down_text")
        assertNull(box.unseal(text.dropLast(2) + "AA"))
        assertNull(box.unseal(s("up_text")))                                     // its own message, sent back
        assertNull(Box(code.key("up"), code.key("down"), "another-channel-000000").unseal(text))
        for (junk in listOf("", "A", "hello world", "AQ", text.replaceFirst("A", "B"))) assertNull(junk, box.unseal(junk))
    }

    @Test fun `both screens show the same six digits`() {
        assertEquals(s("pair_number"), code.number(s("phone_key").unb64(), s("reveal").unb64()))
    }

    @Test fun `a PC that did not draw the code is found out`() {
        assertNull(code.number(s("phone_key").unb64(), ByteArray(16)))
    }

    @Test fun `the phone signs what the PC checks`() {
        val key = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(s("phone_key").unb64()))
        val signature = Signature.getInstance("SHA256withECDSA").apply { initVerify(key) }
        signature.update(signed(s("command").unb64()))
        assertTrue(signature.verify(s("signature").unb64()))
    }

    @Test fun `commands say what the PC expects`() {
        assertSays(JSONObject("""{"v":1,"a":"start","m":"PAPER","t":1798042706,"n":"x1"}"""), Command.Start(Mode.PAPER).payload(1798042706, "x1"))
        assertSays(JSONObject("""{"v":1,"a":"stop","t":5,"n":"x2"}"""), Command.Stop.payload(5, "x2"))
        val asked = State(Stage.PAIRED).heard(JSONObject().put("k", "status").put("on", "off").put("t", 1).put("signin", v.getJSONObject("signin")), 0)
        val answer = Command.Approve(asked.request!!).payload(1798042706, "x3")
        assertEquals(v.getJSONObject("signin_command").toMap(), answer.toMap())        // a number stays a number, or the PC refuses it
    }

    @Test fun `only the code of a ZILLERS PC is accepted`() {
        fun code(relay: String = "https%3A%2F%2Fntfy.sh", channel: String = s("channel"), secret: String = s("secret"),
                 promise: String = s("commitment"), start: String = "zillers://pair") = "$start?r=$relay&c=$channel&k=$secret&p=$promise"
        assertEquals("https://ntfy.sh", Code.read(code())!!.relay)
        assertEquals("https://push.example.com/x", Code.read(code("https%3A%2F%2Fpush.example.com%2Fx%2F"))!!.relay)
        assertEquals("http://127.0.0.1:8931", Code.read(code("http%3A%2F%2F127.0.0.1%3A8931"))!!.relay)          // for tests by cable
        val refused = listOf(null, "", "hello", "https://example.com/?r=1", code(start = "https://pair"), code(start = "zillers://other"),
            code("http%3A%2F%2Fntfy.sh"), code("http%3A%2F%2F127.0.0.1.example.com"), code("ftp%3A%2F%2Fntfy.sh"), code("https%3A%2F%2Fa%40ntfy.sh"), code(""),
            code(channel = "short"), code(channel = "a%2Fb%2Fc%2Fd%2Fe%2Ff%2Fg%2Fh%2Fi%2Fj%2Fk%2Fl"), code(secret = "AAAA"), code(secret = "%25%25"),
            code(promise = "AAAA"), "zillers://pair", "zillers://pair?r=https%3A%2F%2Fntfy.sh")
        for (text in refused) assertNull(text, Code.read(text))
    }
}
