package online.zienorganisation.zillers

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONException
import org.json.JSONObject

/** The message service takes no more messages from this internet address for now. */
class Refused : IOException()

/** The message service (ntfy) between phone and PC. It only sees sealed texts. */
class Relay(private val base: String) {

    /** Reaches whoever listens right now: the service does not store it or pass it on to Google. */
    suspend fun publish(topic: String, text: String) = withContext(Dispatchers.IO) {
        val connection = connection(topic, silence = 15_000)
        try {
            connection.doOutput = true                          // makes it a POST
            connection.setRequestProperty("Cache", "no")
            connection.setRequestProperty("Firebase", "no")
            connection.setRequestProperty("Content-Type", "text/plain")
            connection.outputStream.use { it.write(text.toByteArray()) }
            connection.check()
        } finally {
            connection.disconnect()
        }
    }

    /** The messages of a topic, and first an empty one once the connection stands. Ends or fails when it breaks. */
    fun listen(topic: String): Flow<String> = callbackFlow {
        val connection = connection("$topic/json", silence = 75_000)            // a sign of life comes every 45 s
        launch {
            try {
                connection.check()
                connection.inputStream.bufferedReader().forEachLine { line -> message(line)?.let(::trySend) }
                close()
            } catch (e: IOException) {
                close(e)
            }
        }
        awaitClose { connection.disconnect() }                  // also ends the reading above
    }.flowOn(Dispatchers.IO)

    private fun message(line: String): String? = try {
        val event = JSONObject(line)
        when (event.optString("event")) {
            "open" -> ""
            "message" -> event.optString("message").ifEmpty { null }
            else -> null
        }
    } catch (_: JSONException) {
        null
    }

    private fun HttpURLConnection.check() {
        if (responseCode == 429) throw Refused()
        if (responseCode !in 200..299) throw IOException("HTTP $responseCode")
    }

    private fun connection(path: String, silence: Int) = (URL("$base/$path").openConnection() as HttpURLConnection).apply {
        connectTimeout = 10_000
        readTimeout = silence
        useCaches = false
        setRequestProperty("User-Agent", "phone-link/1")
        setRequestProperty("Accept-Encoding", "identity")       // packed answers would arrive late
    }
}
