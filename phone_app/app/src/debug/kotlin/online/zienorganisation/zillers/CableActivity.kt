package online.zienorganisation.zillers

import android.os.Bundle

/**
 * Only in test builds: takes the text of the QR code by cable, for the emulator, which has no camera.
 * adb shell am start -n online.zienorganisation.zillers/.CableActivity --es code "'zillers://pair?...'"
 */
class CableActivity : MainActivity() {
    override fun onPostCreate(savedInstanceState: Bundle?) {
        super.onPostCreate(savedInstanceState)
        intent.getStringExtra("code")?.let(::pair)
    }
}
