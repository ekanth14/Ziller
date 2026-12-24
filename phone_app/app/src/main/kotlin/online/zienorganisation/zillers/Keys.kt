package online.zienorganisation.zillers

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.KeyProtection
import android.security.keystore.StrongBoxUnavailableException
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.UnrecoverableKeyException
import java.security.spec.ECGenParameterSpec
import javax.crypto.SecretKey

/** The phone's keys. They stay in its security hardware: this app can use them, nobody can read them. */
object Keys {
    private const val SIGN = "sign"
    private val store by lazy { KeyStore.getInstance("AndroidKeyStore").apply { load(null) } }

    /** A new signing key. Every signature needs a finger, and a finger added to the phone later makes the key useless. */
    fun renew() {
        fun make(chip: Boolean) = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore").run {
            initialize(KeyGenParameterSpec.Builder(SIGN, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
                .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
                .setInvalidatedByBiometricEnrollment(true)
                .setIsStrongBoxBacked(chip)
                .build())
            generateKeyPair()
        }
        try {
            make(chip = true)                                   // Pixel: the Titan chip
        } catch (_: StrongBoxUnavailableException) {
            make(chip = false)                                  // the protected part of the processor
        }
    }

    /** The half the PC may know. */
    val public: ByteArray get() = store.getCertificate(SIGN).publicKey.encoded

    /** Locked until a finger opens it, for one signature. Throws a GeneralSecurityException when the key is of no more use. */
    fun signature(): Signature =
        Signature.getInstance("SHA256withECDSA").apply { initSign(store.getKey(SIGN, null) as PrivateKey?) }

    /** Puts the two message keys away. The secret from the QR code itself is not kept anywhere. */
    fun keep(code: Code) {
        for ((way, purpose) in listOf("up" to KeyProperties.PURPOSE_ENCRYPT, "down" to KeyProperties.PURPOSE_DECRYPT))
            store.setEntry(way, KeyStore.SecretKeyEntry(code.key(way)), KeyProtection.Builder(purpose)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build())
    }

    /** Throws a GeneralSecurityException when they are gone. */
    fun box(channel: String): Box {
        fun key(way: String) = store.getKey(way, null) as SecretKey? ?: throw UnrecoverableKeyException(way)
        return Box(key("up"), key("down"), channel)
    }

    fun forget() = store.aliases().toList().forEach(store::deleteEntry)
}
