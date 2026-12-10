// http.h – Anfragen an cme-web (/client/v1/...) über WinHTTP, wie ClientAPI.swift.
// Synchron: nur aus Hintergrundthreads aufrufen.
#pragma once
#include <string>
#include <vector>
#include "json.h"

struct HttpResult {
	int status = 0;           // HTTP-Status, 0 = keine Verbindung
	std::string body;
	std::string error;        // Text für die Anzeige (leer bei 200)
	Json json;
	bool ok() const { return status == 200; }
};

namespace ClientAPI {
// path z.B. "/client/v1/info", query als Schlüssel/Wert-Paare
HttpResult Get(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query,
               int timeoutMs = 6000);
HttpResult Post(const std::string &path, const std::string &jsonBody, int timeoutMs = 6000);

HttpResult Info();                                  // Einstellungen für die App
HttpResult Events(long long since, int wait);       // Long-Poll (gehalten, Lobby, ...)
HttpResult ReportHeld(bool held, const std::string &callId, const std::string &localTag,
                      const std::string &remoteTag, const std::string &remoteURI, const std::string &remoteName);
}

std::string UrlEncode(const std::string &s);
