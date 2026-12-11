// settings.h – Einstellungen (Registry HKCU\Software\CME Phone, Geheimnisse per DPAPI verschlüsselt).
// Wie PhoneSettings.swift: In der App stehen nur Nebenstelle, cme-web-Adresse, App-Schlüssel und Gerätename,
// alles Weitere kommt von cme-web (GET /client/v1/info).
#pragma once
#include <string>
#include <vector>

struct Json;

struct Settings {
	// vom Benutzer
	std::string cmeWebURL;         // z.B. https://cme.example.de
	std::string appToken;          // App-Schlüssel (cme-web → Softphone)
	std::string extensionNumber;   // Nebenstelle / Rufnummer
	std::string deviceLabel;       // Gerätename wie in cme-web (Tab Softphone → Mobilgeräte)
	std::string displayName;
	std::string audioInputId;      // WASAPI-Geräte-ID, leer = Standard
	std::string audioOutputId;
	bool codecG722 = true, codecPCMA = true, codecPCMU = true, codecOpus = true;
	bool autostart = true;
	bool videoEnabled = true;      // Videoanrufe (Kamera, H.264); aus = nur Ton, auch bei Angeboten mit Video
	std::string videoDeviceId;     // Kamera (symbolischer Link aus cmesip_video_devices), leer = erste

	// von cme-web
	std::string cmeHost;           // SIP-Domain (Request-URIs)
	std::string cmeIP;             // IP der CME (From beim Übernehmen)
	std::string gatewayHost = "";
	int gatewayPort = 5062;
	std::string transport = "tcp"; // tcp | tls
	std::string authUser;
	std::string password;
	std::string voicemailNumber;
	std::string publicDomain;
	std::string provisioningStatus;
	bool recordingAvailable = false;

	// intern
	std::string sipInstance;       // feste +sip.instance (urn:uuid:...)
	long long eventsSince = 0;

	void load();
	void save() const;

	bool hasCmeWeb() const { return !cmeWebURL.empty() && !appToken.empty(); }
	bool isConfigured() const { return !extensionNumber.empty() && !cmeHost.empty() && !gatewayHost.empty(); }
	// Pool der Mobilgeräte in der CME (Gerätename im Contact)
	std::string mobilePoolName() const;
	// Werte aus /client/v1/info übernehmen; true = Konto muss neu angemeldet werden
	bool apply(const Json &info);
	std::string accountFingerprint() const;
	std::string codecList() const;   // baresip-Namen in fester Reihenfolge
};

extern Settings g_settings;
// Schreiben nur im Hauptthread und unter dieser Sperre; Hintergrundthreads lesen über SettingsCopy()
#include <mutex>
extern std::mutex g_settingsLock;
Settings SettingsCopy();

// Autostart (HKCU\...\Run) und Protokoll-Handler tel:/sip:/callto: registrieren
void ApplyAutostart(bool on);
void RegisterUrlHandlers();
