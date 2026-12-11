package de.wiederhol.cmephone

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** Anfragen an cme-web unter /client/v1/ (wie ClientAPI in der Windows-App). Nur im Hintergrund aufrufen. */
object CmeWebApi {

    class Result(val ok: Boolean, val json: JSONObject?, val error: String)

    /** Einstellungen für die App: Gateway, Konto, Passwort des Mobilgeräts. */
    fun info(s: Settings): Result {
        val query = "ext=" + enc(s.extension) +
            (if (s.deviceLabel.isNotEmpty()) "&device=" + enc(s.deviceLabel) else "") +
            "&tls=1" // TLS zum Gateway; auch von unterwegs ohne VPN
        return get(s, "/client/v1/info?$query")
    }

    private fun enc(v: String): String = URLEncoder.encode(v, "UTF-8")

    private fun baseUrl(s: Settings): String {
        var b = s.cmeWebUrl.trim().trimEnd('/')
        if (b.isNotEmpty() && !b.startsWith("http", ignoreCase = true)) b = "https://$b"
        return b
    }

    private fun get(s: Settings, path: String): Result {
        val base = baseUrl(s)
        if (base.isEmpty()) return Result(false, null, "cme-web-Adresse fehlt")
        return try {
            val conn = URL(base + path).openConnection() as HttpURLConnection
            conn.requestMethod = "GET"
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("Authorization", "Bearer " + s.appToken)
            conn.setRequestProperty("Accept", "application/json")
            conn.setRequestProperty("User-Agent", "CME Phone (Android)")
            val code = conn.responseCode
            val stream = if (code < 400) conn.inputStream else conn.errorStream
            val body = stream?.bufferedReader()?.use { it.readText() } ?: ""
            conn.disconnect()
            val json = try { JSONObject(body) } catch (e: Exception) { null }
            if (code == 200 && json != null && json.optBoolean("ok", false)) {
                Result(true, json, "")
            } else {
                val msg = json?.optString("error")?.takeIf { it.isNotEmpty() } ?: "HTTP $code"
                Result(false, json, "cme-web: $msg")
            }
        } catch (e: Exception) {
            Result(false, null, "cme-web nicht erreichbar: ${e.javaClass.simpleName}")
        }
    }
}
