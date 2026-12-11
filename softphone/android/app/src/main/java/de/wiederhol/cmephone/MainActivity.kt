package de.wiederhol.cmephone

import android.os.Bundle
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import de.wiederhol.cmephone.sip.CmeSipNative

class MainActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Prüft nur, dass die SIP-Schicht lädt. Die echte Oberfläche folgt in Schritt 3.
        val status = try {
            "SIP-Schicht geladen, Gespräche: ${CmeSipNative.nativeCallCount()}"
        } catch (e: UnsatisfiedLinkError) {
            "SIP-Schicht fehlt: ${e.message}"
        }
        setContentView(TextView(this).apply { text = status; setPadding(48, 48, 48, 48) })
    }
}
