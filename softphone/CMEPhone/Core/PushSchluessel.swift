import Foundation
import CryptoKit
import Security

/// Schlüssel dieses Geräts für verschlüsselte Anrufer-Angaben im VoIP-Push (Installation ohne CME, B4).
/// cme-web gibt ihn nur über TLS (`push_key` in /client/v1/info); der push-relay verschlüsselt damit Name und
/// Nummer (AES-256-GCM, `enc` = nonce ‖ Chiffrat ‖ Tag = `AES.GCM.SealedBox.combined`, AAD = Call-ID).
/// Liegt im Schlüsselbund, lesbar nach dem ersten Entsperren: PushKit weckt die App auch bei gesperrtem Gerät.
/// Der Schlüssel selbst kommt nie ins Protokoll.
enum PushSchluessel {
    private static let dienst = "de.wiederhol.cmephone.push"
    private static let konto = "push-key"

    private static var basisAnfrage: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: dienst,
         kSecAttrAccount as String: konto]
    }

    private static func laden() -> Data? {
        var q = basisAnfrage
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var ergebnis: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &ergebnis) == errSecSuccess,
              let d = ergebnis as? Data, d.count == 32 else { return nil }
        return d
    }

    /// Base64 von 32 Byte aus cme-web speichern (ersetzt einen vorhandenen). Falsches Format: false, nichts geändert.
    @discardableResult
    static func speichern(_ base64: String) -> Bool {
        guard let d = Data(base64Encoded: base64), d.count == 32 else { return false }
        if laden() == d { return true }
        SecItemDelete(basisAnfrage as CFDictionary)
        var q = basisAnfrage
        q[kSecValueData as String] = d
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }

    static func loeschen() {
        SecItemDelete(basisAnfrage as CFDictionary)
    }

    static var vorhanden: Bool { laden() != nil }

    /// Erste 8 Hex-Zeichen von SHA-256 über die 32 Rohbytes (wie `push_key_id` in phoneapp.py)
    static var id: String? {
        guard let d = laden() else { return nil }
        return SHA256.hash(data: d).prefix(4).map { String(format: "%02x", $0) }.joined()
    }

    /// `enc` aus dem Push entschlüsseln; nil, wenn kein Schlüssel da ist oder er nicht passt.
    static func entschluesseln(_ enc: String, callId: String) -> (fromURI: String, name: String)? {
        guard let roh = laden(), let daten = Data(base64Encoded: enc) else { return nil }
        do {
            let box = try AES.GCM.SealedBox(combined: daten)
            let klar = try AES.GCM.open(box, using: SymmetricKey(data: roh), authenticating: Data(callId.utf8))
            guard let obj = try JSONSerialization.jsonObject(with: klar) as? [String: Any] else { return nil }
            return (obj["from-uri"] as? String ?? "", obj["display-name"] as? String ?? "")
        } catch {
            return nil
        }
    }
}
