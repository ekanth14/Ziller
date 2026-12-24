package online.zienorganisation.zillers

import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder
import java.security.GeneralSecurityException
import java.security.MessageDigest
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.json.JSONException
import org.json.JSONObject

fun ByteArray.b64(): String = Base64.getUrlEncoder().withoutPadding().encodeToString(this)

/** Throws IllegalArgumentException when it is no base64url. */
fun String.unb64(): ByteArray = Base64.getUrlDecoder().decode(this)

/** What is signed: never the message alone, so this key is good for nothing else. */
fun signed(payload: ByteArray): ByteArray = "zillers-phone 1\n".toByteArray() + payload

private fun sha256(vararg parts: ByteArray): ByteArray =
    MessageDigest.getInstance("SHA-256").run { parts.forEach(::update); digest() }

/**
 * Sealed messages: AES-256-GCM, one key per direction. The PC has the same in Python (cryptoscope/phone_link/box.py).
 * Text on the wire: base64url( 1 | 12-byte nonce | ciphertext and tag ).
 */
class Box(private val up: SecretKey, private val down: SecretKey, private val channel: String) {
    fun seal(body: JSONObject): String {
        val cipher = Cipher.getInstance(GCM)
        cipher.init(Cipher.ENCRYPT_MODE, up)
        cipher.updateAAD(about("up"))
        val sealed = cipher.doFinal(body.toString().toByteArray())
        return (byteArrayOf(1) + cipher.iv + sealed).b64()
    }

    /** Null when the PC did not seal it for this phone. */
    fun unseal(text: String): JSONObject? = try {
        val raw = text.unb64()
        require(raw.size > 13 && raw[0] == 1.toByte())
        val cipher = Cipher.getInstance(GCM)
        cipher.init(Cipher.DECRYPT_MODE, down, GCMParameterSpec(128, raw, 1, 12))
        cipher.updateAAD(about("down"))
        JSONObject(String(cipher.doFinal(raw, 13, raw.size - 13)))
    } catch (_: GeneralSecurityException) {
        null
    } catch (_: IllegalArgumentException) {
        null
    } catch (_: JSONException) {
        null
    }

    private fun about(way: String) = "zillers-phone 1|$way|$channel".toByteArray()

    private companion object {
        const val GCM = "AES/GCM/NoPadding"
    }
}

/** The QR code on the System page: where the PC listens, a secret for the messages, and the PC's promise of a number. */
class Code private constructor(val relay: String, val channel: String, private val secret: ByteArray, private val promise: ByteArray) {

    /** HKDF-SHA256. "up" is from the phone to the PC, "down" the way back. */
    fun key(way: String): SecretKey {
        fun mac(key: ByteArray, data: ByteArray) =
            Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(data) }
        return SecretKeySpec(mac(mac(channel.toByteArray(), secret), "zillers-phone 1 $way".toByteArray() + 1), "AES")
    }

    /**
     * The six digits both screens show. Null when the number the PC reveals is not the one it promised in the code: then
     * somebody else is answering.
     */
    fun number(publicKey: ByteArray, reveal: ByteArray): String? {
        if (!MessageDigest.isEqual(sha256(reveal).copyOf(16), promise)) return null
        val hash = sha256("zillers-pair".toByteArray(), publicKey, reveal).copyOf(8)
        return java.math.BigInteger(1, hash).mod(1_000_000.toBigInteger()).toString().padStart(6, '0')
    }

    companion object {
        fun read(text: String?): Code? = try {
            val uri = URI(text.orEmpty())
            require(uri.scheme == "zillers" && uri.host == "pair")
            val parts = uri.rawQuery.orEmpty().split("&").associate {
                it.substringBefore("=") to URLDecoder.decode(it.substringAfter("=", ""), "UTF-8")
            }
            val relay = parts.getValue("r").trimEnd('/')
            require(trusted(URI(relay)))
            val channel = parts.getValue("c")
            require(Regex("[A-Za-z0-9_-]{20,64}").matches(channel))
            val secret = parts.getValue("k").unb64()
            val promise = parts.getValue("p").unb64()
            require(secret.size == 32 && promise.size == 16)
            Code(relay, channel, secret, promise)
        } catch (_: URISyntaxException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        } catch (_: NoSuchElementException) {
            null
        }

        /** Encrypted, or by cable to this very phone (adb reverse, for tests). */
        private fun trusted(relay: URI) = relay.userInfo == null && relay.host != null &&
            (relay.scheme == "https" || relay.scheme == "http" && relay.host == "127.0.0.1")
    }
}
