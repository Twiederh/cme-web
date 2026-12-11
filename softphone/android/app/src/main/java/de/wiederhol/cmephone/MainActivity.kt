package de.wiederhol.cmephone

import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

/** Startseite: Anmeldung, Wählen, Gespräche mit Halten/Stumm/Auflegen, Protokoll. */
class MainActivity : AppCompatActivity() {

    private lateinit var statusView: TextView
    private lateinit var dialField: EditText
    private lateinit var callsBox: LinearLayout
    private lateinit var logView: TextView

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        SipCore.init(applicationContext)

        val pad = (16 * resources.displayMetrics.density).toInt()
        statusView = TextView(this).apply { textSize = 16f }
        dialField = EditText(this).apply {
            hint = "Nummer oder Adresse"
            inputType = InputType.TYPE_CLASS_PHONE
        }
        callsBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        logView = TextView(this).apply {
            textSize = 12f
            typeface = android.graphics.Typeface.MONOSPACE
        }

        val dialButton = Button(this).apply {
            text = "Anrufen"
            setOnClickListener {
                SipCore.dial(dialField.text.toString().trim())
                dialField.setText("")
            }
        }
        val settingsButton = Button(this).apply {
            text = "Einstellungen"
            setOnClickListener { startActivity(Intent(this@MainActivity, SettingsActivity::class.java)) }
        }

        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
            addView(statusView)
            addView(dialField)
            addView(dialButton, match())
            addView(callsBox, match())
            addView(settingsButton, match())
            addView(TextView(this@MainActivity).apply { text = "Protokoll"; gravity = Gravity.START })
            addView(logView, match())
        }
        setContentView(ScrollView(this).apply { addView(content) })

        requestNeededPermissions()
        ContextCompat.startForegroundService(this, Intent(this, CmeSipService::class.java))
        handleCallIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleCallIntent(intent)
    }

    /** Aus der Anrufbenachrichtigung: über dem Sperrbildschirm zeigen, bei "Annehmen" gleich annehmen. */
    private fun handleCallIntent(i: Intent?) {
        if (i == null) return
        val answer = i.action == CallNotification.ACTION_ANSWER
        if (answer || i.getBooleanExtra(CallNotification.EXTRA_INCOMING, false)) {
            if (Build.VERSION.SDK_INT >= 27) {
                setShowWhenLocked(true)
                setTurnScreenOn(true)
            }
        }
        if (i.action == CallNotification.ACTION_TAKEOVER) {
            CallNotification.heldFromIntent(i)?.let { SipCore.takeOver(it) }
            i.action = null
            return
        }
        if (answer) {
            val id = i.getStringExtra(CallNotification.EXTRA_CALL) ?: return
            CallNotification.cancel(this, id)
            SipCore.answer(id)
            i.action = null   // bei Drehen/Neuaufbau nicht erneut annehmen
        }
    }

    private fun match() = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)

    private fun requestNeededPermissions() {
        val wanted = mutableListOf(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33) wanted.add(Manifest.permission.POST_NOTIFICATIONS)
        val missing = wanted.filter {
            ContextCompat.checkSelfPermission(this, it) != android.content.pm.PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) permissions.launch(missing.toTypedArray())
    }

    override fun onResume() {
        super.onResume()
        SipCore.onChange = { render() }
        render()
    }

    override fun onPause() {
        super.onPause()
        SipCore.onChange = null
    }

    private fun render() {
        val s = Settings(this)
        val prov = if (s.provisioningStatus.isNotEmpty()) "\n${s.provisioningStatus}" else ""
        statusView.text = SipCore.regText + prov

        callsBox.removeAllViews()
        // Android 14+: Vollbild-Anrufe auf dem Sperrbildschirm muss der Nutzer erlauben
        if (!CallNotification.canFullScreen(this)) {
            callsBox.addView(TextView(this).apply {
                text = "Anrufe bei gesperrtem Gerät werden nur klein angezeigt. Bitte Vollbild-Benachrichtigungen erlauben."
            })
            callsBox.addView(Button(this).apply {
                text = "Vollbild erlauben"
                setOnClickListener {
                    startActivity(
                        Intent(android.provider.Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT)
                            .setData(android.net.Uri.parse("package:$packageName"))
                    )
                }
            }, match())
        }
        // Gespräche, die ein anderes Gerät der Nummer hält
        for (h in SipCore.held.values.toList()) {
            callsBox.addView(TextView(this).apply {
                text = "${h.title} – gehalten" + (if (h.holder.isNotEmpty()) " (${h.holder})" else "")
                textSize = 16f
            })
            callsBox.addView(Button(this).apply {
                text = "Übernehmen"
                setOnClickListener { SipCore.takeOver(h) }
            }, match())
        }
        for (c in SipCore.calls.values) {
            callsBox.addView(TextView(this).apply {
                text = "${c.peer} – ${c.state}" + (if (c.muted) " · stumm" else "") + (if (c.held) " · gehalten" else "")
                textSize = 16f
            })
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            if (c.incoming && !c.established) {
                row.addView(Button(this).apply {
                    text = "Annehmen"
                    setOnClickListener { SipCore.answer(c.id) }
                })
                row.addView(Button(this).apply {
                    text = "Ablehnen"
                    setOnClickListener { SipCore.hangup(c.id, 603) }
                })
            } else {
                row.addView(Button(this).apply {
                    text = if (c.held) "Fortsetzen" else "Halten"
                    setOnClickListener { SipCore.hold(c.id, !c.held) }
                })
                row.addView(Button(this).apply {
                    text = if (c.muted) "Ton an" else "Stumm"
                    setOnClickListener { SipCore.mute(c.id, !c.muted) }
                })
                row.addView(Button(this).apply {
                    text = "Auflegen"
                    setOnClickListener { SipCore.hangup(c.id, 0) }
                })
            }
            callsBox.addView(row)
        }

        logView.text = SipCore.log.joinToString("\n")
    }
}
