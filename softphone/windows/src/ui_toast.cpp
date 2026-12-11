// ui_toast.cpp – Anruf-Fenster unten rechts (wie CallToast.swift auf dem Mac)
//   eingehend:     Voicemail · Ablehnen · Annehmen
//   ausgehend:     Auflegen
//   im Gespräch:   Stumm · Halten · Tasten · (Video) · Auflegen
//   gehalten auf einem anderen Gerät derselben Nummer: Schließen · Übernehmen
#include "app.h"
#include "settings.h"
#include "sip.h"
#include <dwmapi.h>
#include <mmsystem.h>
#include <windowsx.h>
#include <algorithm>

namespace {

enum class Phase { None, Incoming, Outgoing, Active, Held };

struct Button {
	int id;
	std::wstring label;
	COLORREF color;
	RECT rc;
};

enum { B_VOICEMAIL = 1, B_DECLINE, B_ACCEPT, B_HANGUP, B_MUTE, B_HOLD, B_KEYS, B_CLOSE, B_TAKEOVER, B_VIDEO };

HWND g_toast = nullptr;
Phase g_phase = Phase::None;
std::string g_callId;          // Gespräch bzw. gehaltenes Gespräch (Call-ID)
std::vector<Button> g_buttons;
int g_hover = 0;
bool g_ringing = false;

const COLORREF kBg = RGB(32, 33, 36), kText = RGB(240, 240, 240), kSub = RGB(170, 172, 178);
const COLORREF kGreen = RGB(48, 176, 88), kRed = RGB(222, 60, 60), kGray = RGB(84, 86, 92), kOrange = RGB(230, 140, 30);

int Scale(int v) { return MulDiv(v, g_toast ? (int)GetDpiForWindow(g_toast) : 96, 96); }

std::string DisplayNumber(const std::string &uri)
{
	std::string u = uri;
	if (u.rfind("sip:", 0) == 0) u = u.substr(4);
	size_t semi = u.find(';');
	if (semi != std::string::npos) u = u.substr(0, semi);
	size_t at = u.find('@');
	if (at == std::string::npos)
		return u;
	std::string user = u.substr(0, at), host = u.substr(at + 1);
	bool numeric = !user.empty() && user.find_first_not_of("+0123456789*#") == std::string::npos;
	// Rufnummern ohne Domain zeigen, Adressen (name@domain) vollständig
	return numeric ? user : u;
}

const Call *CurrentCall()
{
	const auto &cs = g_sip.calls();
	for (auto &c : cs)
		if (c.incoming && !c.answered())
			return &c;
	for (auto &c : cs)
		if (c.answered() && !c.heldLocal)
			return &c;
	for (auto &c : cs)
		if (c.answered())
			return &c;
	return cs.empty() ? nullptr : &cs.front();
}

std::wstring Duration(time_t since)
{
	long s = (long)(time(nullptr) - since);
	if (s < 0) s = 0;
	wchar_t b[32];
	if (s >= 3600)
		swprintf_s(b, L"%ld:%02ld:%02ld", s / 3600, (s / 60) % 60, s % 60);
	else
		swprintf_s(b, L"%02ld:%02ld", s / 60, s % 60);
	return b;
}

std::wstring CodecText(const std::string &info)
{
	// "codec=G722/16000 menc=srtp vcodec=-" → "G.722 · SRTP"
	std::wstring r;
	size_t p = info.find("codec=");
	if (p != std::string::npos) {
		std::string c = info.substr(p + 6, info.find_first_of("/ ", p + 6) - (p + 6));
		if (c == "G722") c = "G.722";
		else if (c == "PCMA") c = "G.711 A";
		else if (c == "PCMU") c = "G.711 µ";
		else if (c == "opus") c = "Opus";
		r = W(c);
	}
	if (info.find("menc=srtp") != std::string::npos)
		r += L" · SRTP";
	return r;
}

void Ring(bool on)
{
	if (on == g_ringing)
		return;
	g_ringing = on;
	if (on) {
		std::wstring f = L"C:\\Windows\\Media\\Ring01.wav";
		if (!PlaySoundW(f.c_str(), nullptr, SND_FILENAME | SND_ASYNC | SND_LOOP | SND_NODEFAULT))
			PlaySoundW(L"SystemExclamation", nullptr, SND_ALIAS | SND_ASYNC);
	} else {
		PlaySoundW(nullptr, nullptr, 0);
	}
}

void Layout()
{
	RECT rc;
	GetClientRect(g_toast, &rc);
	int pad = Scale(14), h = Scale(36), gap = Scale(8);
	int n = (int)g_buttons.size();
	if (!n)
		return;
	int w = (rc.right - 2 * pad - (n - 1) * gap) / n;
	int y = rc.bottom - pad - h;
	for (int i = 0; i < n; i++) {
		int x = pad + i * (w + gap);
		g_buttons[i].rc = { x, y, x + w, y + h };
	}
}

void Place()
{
	int w = Scale(380), h = Scale(150);
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	int m = Scale(16);
	SetWindowPos(g_toast, HWND_TOPMOST, wa.right - w - m, wa.bottom - h - m, w, h, SWP_NOACTIVATE);
}

void Paint(HWND h)
{
	PAINTSTRUCT ps;
	HDC dc0 = BeginPaint(h, &ps);
	RECT rc;
	GetClientRect(h, &rc);
	HDC dc = CreateCompatibleDC(dc0);
	HBITMAP bmp = CreateCompatibleBitmap(dc0, rc.right, rc.bottom);
	HGDIOBJ oldBmp = SelectObject(dc, bmp);
	HBRUSH bg = CreateSolidBrush(kBg);
	FillRect(dc, &rc, bg);
	DeleteObject(bg);
	SetBkMode(dc, TRANSPARENT);

	int dpi = (int)GetDpiForWindow(h);
	HFONT big = CreateFontW(-MulDiv(15, dpi, 72), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HFONT fontSmall = CreateFontW(-MulDiv(10, dpi, 72), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HFONT btn = CreateFontW(-MulDiv(10, dpi, 72), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");

	std::wstring title, sub, extra;
	const Call *c = g_phase == Phase::Held ? nullptr : g_sip.find(g_callId);
	if (c) {
		std::string num = DisplayNumber(c->remoteURI);
		title = W(c->name.empty() ? num : c->name);
		std::wstring n2 = c->name.empty() ? L"" : W(num) + L" · ";
		switch (g_phase) {
		case Phase::Incoming: sub = n2 + L"Eingehender Anruf"; break;
		case Phase::Outgoing:
			sub = n2 + (c->state == CallState::Ringing ? L"Klingelt …" : c->state == CallState::Early ? L"Verbindung …" : L"Wählt …");
			break;
		default: {
			sub = n2 + Duration(c->established ? c->established : c->created);
			std::wstring codec = CodecText(c->info);
			if (!codec.empty()) sub += L" · " + codec;
			if (c->video) sub += L" · Video";
			if (c->heldLocal) sub += L" · Gehalten";
			else if (c->heldRemote) sub += L" · Gegenstelle hält";
			if (g_sip.muted()) sub += L" · Stumm";
		}
		}
		size_t others = g_sip.calls().size() - 1;
		if (others)
			extra = L"+" + std::to_wstring(others) + (others == 1 ? L" weiteres Gespräch" : L" weitere Gespräche");
	} else if (g_phase == Phase::Held) {
		for (auto &hc : g_sip.heldOnLine())
			if (hc.callId == g_callId) {
				std::string num = DisplayNumber(hc.remoteURI);
				title = W(hc.remoteName.empty() ? num : hc.remoteName);
				sub = (hc.remoteName.empty() ? L"" : W(num) + L" · ") + L"Gehalten auf " + W(hc.holder.empty() ? "anderem Gerät" : hc.holder);
			}
	}

	int pad = Scale(14);
	RECT r = { pad, pad, rc.right - pad, pad + Scale(26) };
	SelectObject(dc, big);
	SetTextColor(dc, kText);
	DrawTextW(dc, title.c_str(), -1, &r, DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
	r = { pad, pad + Scale(28), rc.right - pad, pad + Scale(48) };
	SelectObject(dc, fontSmall);
	SetTextColor(dc, kSub);
	DrawTextW(dc, sub.c_str(), -1, &r, DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
	if (!extra.empty()) {
		r = { pad, pad + Scale(48), rc.right - pad, pad + Scale(66) };
		DrawTextW(dc, extra.c_str(), -1, &r, DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
	}

	SelectObject(dc, btn);
	for (auto &b : g_buttons) {
		COLORREF col = b.color;
		if (b.id == g_hover)
			col = RGB(std::min(255, GetRValue(col) + 25), std::min(255, GetGValue(col) + 25), std::min(255, GetBValue(col) + 25));
		HBRUSH br = CreateSolidBrush(col);
		HPEN pen = CreatePen(PS_SOLID, 1, col);
		HGDIOBJ ob = SelectObject(dc, br), op = SelectObject(dc, pen);
		RoundRect(dc, b.rc.left, b.rc.top, b.rc.right, b.rc.bottom, Scale(18), Scale(18));
		SelectObject(dc, ob);
		SelectObject(dc, op);
		DeleteObject(br);
		DeleteObject(pen);
		SetTextColor(dc, RGB(255, 255, 255));
		RECT tr = b.rc;
		DrawTextW(dc, b.label.c_str(), -1, &tr, DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_NOPREFIX);
	}

	BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
	SelectObject(dc, oldBmp);
	DeleteObject(bmp);
	DeleteDC(dc);
	DeleteObject(big);
	DeleteObject(fontSmall);
	DeleteObject(btn);
	EndPaint(h, &ps);
}

void Click(int id)
{
	std::string cid = g_callId;
	switch (id) {
	case B_ACCEPT: g_sip.Accept(cid); break;
	case B_DECLINE: g_sip.Decline(cid, false); break;
	case B_VOICEMAIL: g_sip.Decline(cid, true); break;
	case B_HANGUP: g_sip.Hangup(cid); break;
	case B_MUTE: g_sip.SetMuted(!g_sip.muted()); break;
	case B_HOLD:
		if (const Call *c = g_sip.find(cid))
			g_sip.SetHeld(cid, !c->heldLocal);
		break;
	case B_KEYS: ShowDialpad(); break;
	case B_VIDEO: ShowVideo(); break;
	case B_CLOSE: g_sip.DismissHeld(cid); break;
	case B_TAKEOVER:
		for (auto &h : g_sip.heldOnLine())
			if (h.callId == cid) {
				HeldLineCall copy = h;
				g_sip.TakeOver(copy);
				break;
			}
		break;
	}
	ToastUpdate();
}

LRESULT CALLBACK ToastProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_PAINT:
		Paint(h);
		return 0;
	case WM_ERASEBKGND:
		return 1;
	case WM_MOUSEMOVE: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		int hov = 0;
		for (auto &b : g_buttons)
			if (PtInRect(&b.rc, p)) hov = b.id;
		if (hov != g_hover) {
			g_hover = hov;
			InvalidateRect(h, nullptr, FALSE);
		}
		TRACKMOUSEEVENT t{ sizeof(t), TME_LEAVE, h, 0 };
		TrackMouseEvent(&t);
		return 0;
	}
	case WM_MOUSELEAVE:
		g_hover = 0;
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_LBUTTONUP: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		for (auto &b : g_buttons)
			if (PtInRect(&b.rc, p)) {
				Click(b.id);
				return 0;
			}
		return 0;
	}
	case WM_MOUSEACTIVATE:
		return MA_NOACTIVATE;
	case WM_TIMER:
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_DPICHANGED:
		Place();
		Layout();
		return 0;
	case WM_DISPLAYCHANGE:
	case WM_SETTINGCHANGE:
		if (IsWindowVisible(h)) { Place(); Layout(); }
		break;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.lpfnWndProc = ToastProc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"CMEPhoneToast";
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	RegisterClassExW(&wc);
	g_toast = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, wc.lpszClassName, L"CME Phone – Anruf",
	                          WS_POPUP, 0, 0, 380, 150, nullptr, nullptr, g_app.inst, nullptr);
	DWORD corner = 2;   // DWMWCP_ROUND (Windows 11)
	DwmSetWindowAttribute(g_toast, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &corner, sizeof(corner));
	BOOL dark = TRUE;
	DwmSetWindowAttribute(g_toast, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
}

} // namespace

void ToastUpdate()
{
	if (!g_toast)
		Create();
	Phase phase = Phase::None;
	std::string id;
	const Call *c = CurrentCall();
	if (c) {
		id = c->id;
		if (c->incoming && !c->answered()) phase = Phase::Incoming;
		else if (!c->answered()) phase = Phase::Outgoing;
		else phase = Phase::Active;
	} else if (!g_sip.heldOnLine().empty()) {
		phase = Phase::Held;
		id = g_sip.heldOnLine().back().callId;
	}

	Ring(phase == Phase::Incoming);

	if (phase == Phase::None) {
		KillTimer(g_toast, 1);
		ShowWindow(g_toast, SW_HIDE);
		g_phase = Phase::None;
		g_callId.clear();
		return;
	}
	bool changed = phase != g_phase || id != g_callId;
	g_phase = phase;
	g_callId = id;
	g_buttons.clear();
	switch (phase) {
	case Phase::Incoming:
		if (!g_settings.voicemailNumber.empty())
			g_buttons.push_back({ B_VOICEMAIL, L"Voicemail", kGray, {} });
		g_buttons.push_back({ B_DECLINE, L"Ablehnen", kRed, {} });
		g_buttons.push_back({ B_ACCEPT, L"Annehmen", kGreen, {} });
		break;
	case Phase::Outgoing:
		g_buttons.push_back({ B_HANGUP, L"Auflegen", kRed, {} });
		break;
	case Phase::Active:
		g_buttons.push_back({ B_MUTE, g_sip.muted() ? L"Ton an" : L"Stumm", g_sip.muted() ? kOrange : kGray, {} });
		g_buttons.push_back({ B_HOLD, c && c->heldLocal ? L"Fortsetzen" : L"Halten", c && c->heldLocal ? kOrange : kGray, {} });
		g_buttons.push_back({ B_KEYS, L"Tasten", kGray, {} });
		if (c && c->video)
			g_buttons.push_back({ B_VIDEO, L"Video", kGray, {} });
		g_buttons.push_back({ B_HANGUP, L"Auflegen", kRed, {} });
		break;
	case Phase::Held:
		g_buttons.push_back({ B_CLOSE, L"Schließen", kGray, {} });
		g_buttons.push_back({ B_TAKEOVER, L"Übernehmen", kGreen, {} });
		break;
	default:
		break;
	}
	if (changed || !IsWindowVisible(g_toast)) {
		Place();
		ShowWindow(g_toast, SW_SHOWNOACTIVATE);
		SetWindowPos(g_toast, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
	}
	Layout();
	SetTimer(g_toast, 1, 1000, nullptr);
	InvalidateRect(g_toast, nullptr, FALSE);
}
