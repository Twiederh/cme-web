package de.wiederhol.cmephone

import android.os.Bundle
import android.text.InputType
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

/** Einstellungen: cme-web-Adresse, App-Schlüssel, Nebenstelle, Gerätename (wie in der Windows-App). */
class SettingsActivity : AppCompatActivity() {

    private lateinit var url: EditText
    private lateinit var key: EditText
    private lateinit var ext: EditText
    private lateinit var device: EditText
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val s = Settings(this)
        val pad = (16 * resources.displayMetrics.density).toInt()

        fun field(hint: String, value: String, secret: Boolean = false): EditText =
            EditText(this).apply {
                this.hint = hint
                setText(value)
                inputType = if (secret) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                else InputType.TYPE_CLASS_TEXT
            }

        url = field("cme-web-Adresse (z. B. https://cme.example.de)", s.cmeWebUrl)
        key = field("App-Schlüssel", s.appToken, secret = true)
        ext = field("Nebenstelle", s.extension)
        device = field("Gerätename in cme-web (z. B. MOBpixel)", s.deviceLabel)
        status = TextView(this).apply { text = s.provisioningStatus }

        val save = Button(this).apply {
            text = "Speichern und anmelden"
            setOnClickListener {
                s.cmeWebUrl = url.text.toString()
                s.appToken = key.text.toString()
                s.extension = ext.text.toString()
                s.deviceLabel = device.text.toString()
                status.text = "Wird übernommen …"
                SipCore.init(applicationContext)
                ContextCompat.startForegroundService(
                    this@SettingsActivity,
                    android.content.Intent(this@SettingsActivity, CmeSipService::class.java)
                )
                SipCore.startAsync()
                finish()
            }
        }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
            addView(TextView(this@SettingsActivity).apply { text = "Einstellungen" })
            addView(url)
            addView(key)
            addView(ext)
            addView(device)
            addView(save, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(status)
        }
        setContentView(root)
    }
}
