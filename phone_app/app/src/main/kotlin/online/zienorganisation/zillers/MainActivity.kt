package online.zienorganisation.zillers

import android.animation.ValueAnimator
import android.content.Intent
import android.graphics.Color
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricPrompt
import android.os.Bundle
import android.os.CancellationSignal
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import com.google.android.gms.common.moduleinstall.ModuleInstall
import com.google.android.gms.common.moduleinstall.ModuleInstallRequest
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import java.security.GeneralSecurityException
import java.security.Signature
import kotlin.math.abs

open class MainActivity : ComponentActivity(), Actions, SensorEventListener {
    private val remote: Remote by viewModels()
    private val sensors by lazy { getSystemService(SensorManager::class.java) }
    private val light = mutableFloatStateOf(0f)             // degrees; follows how the phone is held

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        setContent {
            val state by remote.state.collectAsState()
            val starting = state.status?.on == On.CHECKS || state.status?.on == On.OPENING
            LaunchedEffect(starting) {                      // the checks take about a minute: keep the screen on
                if (starting) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
            Screen(state, still = !ValueAnimator.areAnimatorsEnabled(), light = light::floatValue, actions = this)
        }
    }

    override fun onStart() {
        super.onStart()
        remote.open()
        if (remote.state.value.stage == Stage.NEW)                  // loads it now, so that it is there when the code is
            ModuleInstall.getClient(this).installModules(ModuleInstallRequest.newBuilder().addApi(scanner()).build())
    }

    override fun onStop() {
        remote.close()
        super.onStop()
    }

    // ---------------------------------------------------------------------------------------- what the screen asks for
    override fun turn(to: Int) {
        remote.turn(to)
        (remote.state.value.asking as? Command.Start)?.let(::confirm)
    }

    override fun confirm(command: Command) {
        remote.ask(command)
        val title = when (command) {
            is Command.Start -> "Start on ${command.mode.label}"
            is Command.Approve -> "Sign in on the PC"
            Command.Stop -> "Stop ZILLERS"
        }
        finger(title, remote::confirmed)
    }

    override fun ignore(request: SignIn) = remote.ignore(request)
    override fun again() = remote.again()
    override fun look(on: Boolean) = remote.look(on)

    override fun scan() {
        if (!ready()) return
        scanner().startScan()
            .addOnSuccessListener { pair(it.rawValue) }
            .addOnFailureListener { remote.note("Google's scanner is not ready yet. Try again in a minute") }
    }

    /** Google's scanner runs outside this app, which therefore needs no access to the camera. */
    private fun scanner() = GmsBarcodeScanning.getClient(this,
        GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build())

    /** A new key for the PC that shows this code. */
    protected fun pair(text: String?) {
        if (!remote.scanned(text)) return
        Keys.renew()
        finger("Pair this phone", remote::offer)
    }

    // ---------------------------------------------------------------------------------------- the finger
    /** Whether the phone knows a finger. If not, opens the settings where one is added. */
    private fun ready(): Boolean {
        when (getSystemService(BiometricManager::class.java).canAuthenticate(BIOMETRIC_STRONG)) {
            BiometricManager.BIOMETRIC_SUCCESS -> return true
            BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> {
                remote.note("Add a fingerprint to this phone first")
                startActivity(Intent(Settings.ACTION_BIOMETRIC_ENROLL).putExtra(Settings.EXTRA_BIOMETRIC_AUTHENTICATORS_ALLOWED, BIOMETRIC_STRONG))
            }
            else -> remote.note("The fingerprint sensor is not available right now")
        }
        return false
    }

    /** One finger, one signature. */
    private fun finger(title: String, signed: (Signature) -> Unit) {
        val signature = try {
            Keys.signature()
        } catch (_: GeneralSecurityException) {             // a finger was added or removed since the pairing
            return remote.forget("The fingerprints on this phone have changed, so its key is void")
        }
        BiometricPrompt.Builder(this)
            .setTitle(title)
            .setAllowedAuthenticators(BIOMETRIC_STRONG)
            .setNegativeButton("Cancel", mainExecutor) { _, _ -> remote.declined("") }
            .build()
            .authenticate(BiometricPrompt.CryptoObject(signature), CancellationSignal(), mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    result.cryptoObject.signature?.let(signed)
                }

                override fun onAuthenticationError(code: Int, text: CharSequence) {
                    val quiet = code == BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED || code == BiometricPrompt.BIOMETRIC_ERROR_CANCELED
                    remote.declined(if (quiet) "" else text.toString())
                }
            })
    }

    // ---------------------------------------------------------------------------------------- the light on the steel
    override fun onResume() {
        super.onResume()
        if (ValueAnimator.areAnimatorsEnabled())
            sensors.getDefaultSensor(Sensor.TYPE_GRAVITY)?.let { sensors.registerListener(this, it, SensorManager.SENSOR_DELAY_GAME) }
    }

    override fun onPause() {
        sensors.unregisterListener(this)
        super.onPause()
    }

    override fun onSensorChanged(event: SensorEvent) {
        val (x, y) = event.values.map { it / SensorManager.GRAVITY_EARTH }
        val target = 95 * x + 60 * (y - .7f)                // sideways, and from flat to upright
        val next = light.floatValue + (target - light.floatValue) * .18f
        if (abs(next - light.floatValue) > .15f) light.floatValue = next
    }

    override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) = Unit
}
