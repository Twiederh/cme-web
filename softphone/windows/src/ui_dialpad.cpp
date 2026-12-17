// ui_dialpad.cpp – Hauptfenster „Anrufe“ mit Wähltastatur (Strg+D, Klick aufs Symbol, Taskleiste).
// Aufbau wie die Anruf-Ansicht gängiger Büro-Telefonie: Reiter oben, Eingabefeld mit Akzentlinie, große Ziffern
// mit Buchstaben darunter, Knopf „Anruf“ mit Kamera-Feld rechts für Videoanrufe (wie am Mac), darunter die eigene
// Nummer und der Status.
//
// Das Fenster hat einen festen Knopf in der Taskleiste: Schließen (X, Esc) minimiert nur. Beenden über das
// Menü des Symbols im Infobereich.
//   * Leer + Anruf wählt die zuletzt gewählte Nummer (wie am Mac).
//   * Langes Drücken von 0 oder * gibt „+“ (wie 0 auf iPhone/Mac).
//   * Im Gespräch schicken die Tasten DTMF, der Knopf legt auf.
#include "app.h"
#include "features.h"
#include "settings.h"
#include "sip.h"
#include "kollegen.h"
#include "chat.h"
#include <windowsx.h>
#include <dwmapi.h>
#include <algorithm>

std::string HistoryLastNumber();   // ui_history.cpp

namespace {

HWND g_pad = nullptr, g_edit = nullptr;
enum { ID_EDIT = 10, TIMER_LONG = 1 };
const char *kKeys = "123456789*0#";
const wchar_t *kLetters[12] = { L"", L"ABC", L"DEF", L"GHI", L"JKL", L"MNO", L"PQRS", L"TUV", L"WXYZ", L"", L"+", L"" };

// Farben (hell)
const COLORREF kBg = RGB(250, 250, 250), kText = RGB(36, 36, 36), kSub = RGB(97, 97, 97);
// Akzent = Blau aus der Mitte des App-Symbols (Verlauf 81,142,242 → 24,168,176), etwas dunkler für weiße Schrift
const COLORREF kAccent = RGB(40, 132, 220), kAccentHover = RGB(28, 110, 192), kAccentLine = RGB(125, 178, 236), kKeyHover = RGB(237, 237, 242),
               kKeyDown = RGB(224, 224, 232), kDisabled = RGB(224, 224, 224), kDisabledText = RGB(166, 166, 166),
               kRed = RGB(196, 49, 75), kRedHover = RGB(170, 38, 62), kLine = RGB(209, 209, 209);

// Bereiche (Client-Koordinaten), bei jeder Größen-/DPI-Änderung neu
enum Hit { H_NONE = 0, H_TAB_PHONE, H_TAB_HISTORY, H_TAB_MEDIA, H_TAB_KOLLEGEN, H_TAB_CHAT, H_BACK, H_CALL, H_MENU, H_VOICEMAIL, H_KEY0 = 100 };
struct Area { int id; RECT rc; };
std::vector<Area> g_areas;
RECT g_editLine{};
int g_hover = H_NONE, g_down = H_NONE;
bool g_longDone = false;        // langes Drücken hat „+“ geschrieben

HFONT g_fTitle, g_fTab, g_fDigit, g_fLetters, g_fEdit, g_fSmall, g_fButton, g_fIcon;
std::wstring g_iconFace;

int Scale(int v) { return MulDiv(v, g_pad ? (int)GetDpiForWindow(g_pad) : (int)GetDpiForSystem(), 96); }

bool FontExists(const wchar_t *face)
{
	LOGFONTW lf{};
	lf.lfCharSet = DEFAULT_CHARSET;
	wcsncpy_s(lf.lfFaceName, face, _TRUNCATE);
	bool found = false;
	HDC dc = GetDC(nullptr);
	EnumFontFamiliesExW(dc, &lf, [](const LOGFONTW *, const TEXTMETRICW *, DWORD, LPARAM p) -> int {
		*(bool *)p = true;
		return 0;
	}, (LPARAM)&found, 0);
	ReleaseDC(nullptr, dc);
	return found;
}

HFONT MakeFont(int pt, int weight, const wchar_t *face = L"Segoe UI")
{
	int dpi = g_pad ? (int)GetDpiForWindow(g_pad) : (int)GetDpiForSystem();
	return CreateFontW(-MulDiv(pt, dpi, 72), 0, 0, 0, weight, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, face);
}

void MakeFonts()
{
	for (HFONT *f : { &g_fTitle, &g_fTab, &g_fDigit, &g_fLetters, &g_fEdit, &g_fSmall, &g_fButton, &g_fIcon })
		if (*f) { DeleteObject(*f); *f = nullptr; }
	if (g_iconFace.empty())   // Windows 11: Segoe Fluent Icons, Windows 10: Segoe MDL2 Assets
		g_iconFace = FontExists(L"Segoe Fluent Icons") ? L"Segoe Fluent Icons" : L"Segoe MDL2 Assets";
	g_fTitle = MakeFont(13, FW_BOLD);
	g_fTab = MakeFont(10, FW_NORMAL);
	g_fDigit = MakeFont(17, 350);   // halbleicht (GDI kennt kein FW_SEMILIGHT)
	g_fLetters = MakeFont(7, FW_NORMAL);
	g_fEdit = MakeFont(12, FW_NORMAL);
	g_fSmall = MakeFont(9, FW_NORMAL);
	g_fButton = MakeFont(10, FW_SEMIBOLD);
	g_fIcon = MakeFont(11, FW_NORMAL, g_iconFace.c_str());
}

bool InCall()
{
	for (auto &c : g_sip.calls())
		if (c.answered() && !c.heldLocal)
			return true;
	return false;
}

// Tischtelefon telefoniert: Tasten gehen als „SendDigits“ ans Telefon
bool DeskInCall() { return DeskActive() && DeskGetStatus().state == DeskState::Busy; }

std::string EditText()
{
	int n = GetWindowTextLengthW(g_edit);
	std::wstring w(n + 1, L'\0');
	GetWindowTextW(g_edit, w.data(), n + 1);
	w.resize(n);
	return U(w);
}

std::string RedialNumber() { return g_sip.lastDialed.empty() ? HistoryLastNumber() : g_sip.lastDialed; }

// Zustand des großen Knopfs
enum class CallBtn { Call, Redial, Disabled, Hangup };
CallBtn CallButtonState()
{
	if (InCall() || DeskInCall())
		return CallBtn::Hangup;
	if (!NormalizeNumber(EditText()).empty())
		return CallBtn::Call;
	return RedialNumber().empty() ? CallBtn::Disabled : CallBtn::Redial;
}

bool g_tabShort = false;   // zu eng für alle Reiter: „Nachr.“ wie am Mac

// „Nachrichten“ ist der Chat (wie am Mac), Voicemail und Aufnahmen stehen unter „Voicemail“
std::wstring TabLabel(int id)
{
	switch (id) {
	case H_TAB_PHONE: return L"Telefon";
	case H_TAB_HISTORY: return L"Anrufliste";
	case H_TAB_MEDIA: {
		int n = MediaNewVoicemails();
		return n ? L"Voicemail (" + std::to_wstring(n) + L")" : L"Voicemail";
	}
	case H_TAB_KOLLEGEN: return L"Kollegen";
	case H_TAB_CHAT: {
		int n = ChatUngelesen();
		std::wstring l = g_tabShort ? L"Nachr." : L"Nachrichten";
		return n > 0 ? l + L" (" + std::to_wstring(n) + L")" : l;
	}
	}
	return L"";
}

int CW()
{
	RECT rc;
	GetClientRect(g_pad, &rc);
	return rc.right;
}

void Layout()
{
	g_areas.clear();
	int w = CW(), pad = Scale(16);
	// Reiter: Breite nach Text, Abstand so groß, wie der Platz bis zum rechten Rand erlaubt
	{
		std::vector<int> ids = { H_TAB_PHONE, H_TAB_HISTORY, H_TAB_MEDIA, H_TAB_KOLLEGEN };
		if (ChatAn())   // Chat bei cme-web eingeschaltet (info.chat)
			ids.push_back(H_TAB_CHAT);
		int n = (int)ids.size(), x = Scale(50), avail = w - Scale(4) - x;
		std::vector<int> tw(n);
		int sum = 0;
		HDC dc = GetDC(g_pad);
		HGDIOBJ of = SelectObject(dc, g_fTab);
		for (int pass = 0; pass < 2; pass++) {
			g_tabShort = pass == 1;
			sum = 0;
			for (int i = 0; i < n; i++) {
				std::wstring l = TabLabel(ids[i]);
				SIZE sz{};
				GetTextExtentPoint32W(dc, l.c_str(), (int)l.size(), &sz);
				tw[i] = sz.cx;
				sum += sz.cx;
			}
			if (sum + n * Scale(4) <= avail)
				break;
		}
		SelectObject(dc, of);
		ReleaseDC(g_pad, dc);
		int gap = std::clamp((avail - sum) / n, Scale(2), Scale(14));
		for (int i = 0; i < n; i++) {
			g_areas.push_back({ ids[i], { x, Scale(14), x + tw[i] + gap, Scale(44) } });
			x += tw[i] + gap;
		}
	}
	// Eingabe
	int ey = Scale(70);
	SetWindowPos(g_edit, nullptr, pad, ey, w - 2 * pad - Scale(36), Scale(30), SWP_NOZORDER | SWP_NOACTIVATE);
	g_areas.push_back({ H_BACK, { w - pad - Scale(32), ey, w - pad, ey + Scale(30) } });
	g_editLine = { pad, ey + Scale(32), w - pad, ey + Scale(34) };
	// Tasten
	int ky = Scale(122), kh = Scale(54), kgap = Scale(4);
	int kw = (w - 2 * pad - 2 * kgap) / 3;
	for (int i = 0; i < 12; i++) {
		int x = pad + (i % 3) * (kw + kgap), y = ky + (i / 3) * (kh + kgap);
		g_areas.push_back({ H_KEY0 + i, { x, y, x + kw, y + kh } });
	}
	// Anruf-Knopf, rechts daneben Videoanruf (wie am Mac, nur wenn Video eingeschaltet ist)
	int cy = ky + 4 * (kh + kgap) + Scale(10), ch = Scale(38);
	if (g_settings.videoEnabled) {
		g_areas.push_back({ H_CALL, { pad, cy, w - pad - Scale(48), cy + ch } });
		g_areas.push_back({ H_MENU, { w - pad - Scale(48), cy, w - pad, cy + ch } });
	} else {
		g_areas.push_back({ H_CALL, { pad, cy, w - pad, cy + ch } });
	}
	// Voicemail (nur mit Voicemail-Nummer)
	if (!g_settings.voicemailNumber.empty()) {
		int vy = cy + ch + Scale(66), vw = Scale(150);
		g_areas.push_back({ H_VOICEMAIL, { (w - vw) / 2, vy, (w + vw) / 2, vy + Scale(32) } });
	}
}

const RECT *AreaRect(int id)
{
	for (auto &a : g_areas)
		if (a.id == id)
			return &a.rc;
	return nullptr;
}

int HitTest(POINT p)
{
	for (auto &a : g_areas)
		if (PtInRect(&a.rc, p))
			return a.id;
	return H_NONE;
}

void Fill(HDC dc, const RECT &r, COLORREF c, int radius = 0)
{
	HBRUSH b = CreateSolidBrush(c);
	if (radius) {
		HPEN pen = CreatePen(PS_SOLID, 1, c);
		HGDIOBJ ob = SelectObject(dc, b), op = SelectObject(dc, pen);
		RoundRect(dc, r.left, r.top, r.right, r.bottom, radius, radius);
		SelectObject(dc, ob);
		SelectObject(dc, op);
		DeleteObject(pen);
	} else {
		FillRect(dc, &r, b);
	}
	DeleteObject(b);
}

void Text(HDC dc, const std::wstring &t, RECT r, HFONT f, COLORREF c, UINT fmt)
{
	SelectObject(dc, f);
	SetTextColor(dc, c);
	DrawTextW(dc, t.c_str(), -1, &r, fmt | DT_NOPREFIX);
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
	HGDIOBJ oldFont = SelectObject(dc, g_fSmall);
	Fill(dc, rc, kBg);
	SetBkMode(dc, TRANSPARENT);
	int pad = Scale(16);

	// Kopf: Symbol, Reiter
	RECT ic = { pad, Scale(16), pad + Scale(28), Scale(44) };
	Fill(dc, ic, kAccent, Scale(8));
	DrawIconEx(dc, ic.left + Scale(4), ic.top + Scale(4), g_app.iconSmall, Scale(20), Scale(20), 0, nullptr, DI_NORMAL);
	if (const RECT *t = AreaRect(H_TAB_PHONE)) {
		Text(dc, TabLabel(H_TAB_PHONE), *t, g_fTab, kText, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
		RECT u = { t->left + Scale(4), t->bottom - Scale(3), t->right - Scale(4), t->bottom };
		Fill(dc, u, kAccent, Scale(3));
	}
	if (const RECT *t = AreaRect(H_TAB_HISTORY)) {
		Text(dc, TabLabel(H_TAB_HISTORY), *t, g_fTab, g_hover == H_TAB_HISTORY ? kText : kSub, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
	}
	if (const RECT *t = AreaRect(H_TAB_MEDIA)) {
		int n = MediaNewVoicemails();
		Text(dc, TabLabel(H_TAB_MEDIA), *t, g_fTab, n ? kAccent : g_hover == H_TAB_MEDIA ? kText : kSub, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
	}
	if (const RECT *t = AreaRect(H_TAB_KOLLEGEN)) {
		Text(dc, TabLabel(H_TAB_KOLLEGEN), *t, g_fTab, g_hover == H_TAB_KOLLEGEN ? kText : kSub, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
	}
	if (const RECT *t = AreaRect(H_TAB_CHAT)) {
		int n = ChatUngelesen();
		Text(dc, TabLabel(H_TAB_CHAT), *t, g_fTab, n > 0 ? kAccent : g_hover == H_TAB_CHAT ? kText : kSub, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
	}

	// Eingabe: Akzentlinie, Löschen-Taste
	Fill(dc, g_editLine, GetFocus() == g_edit ? kAccent : kLine);
	if (const RECT *b = AreaRect(H_BACK)) {
		if (g_hover == H_BACK)
			Fill(dc, *b, kKeyHover, Scale(6));
		Text(dc, L"\xE750", *b, g_fIcon, kSub, DT_SINGLELINE | DT_VCENTER | DT_CENTER);   // Backspace
	}

	// Tasten
	for (int i = 0; i < 12; i++) {
		const RECT *r = AreaRect(H_KEY0 + i);
		if (!r)
			continue;
		if (g_down == H_KEY0 + i)
			Fill(dc, *r, kKeyDown, Scale(8));
		else if (g_hover == H_KEY0 + i)
			Fill(dc, *r, kKeyHover, Scale(8));
		RECT d = *r, l = *r;
		d.bottom = r->top + (r->bottom - r->top) * 62 / 100;
		l.top = d.bottom;
		wchar_t digit[2] = { (wchar_t)kKeys[i], 0 };
		Text(dc, digit, d, g_fDigit, kAccent, DT_SINGLELINE | DT_CENTER | DT_BOTTOM);
		Text(dc, kLetters[i], l, g_fLetters, kSub, DT_SINGLELINE | DT_CENTER | DT_TOP);
	}

	// Anruf-Knopf
	CallBtn st = CallButtonState();
	const RECT *cr = AreaRect(H_CALL), *mr = AreaRect(H_MENU);
	if (cr) {
		bool enabled = st != CallBtn::Disabled;
		bool videoOk = mr && st == CallBtn::Call;   // Videoanruf nur mit eingegebener Nummer
		COLORREF bg = !enabled ? kDisabled : st == CallBtn::Hangup ? kRed : kAccent;
		COLORREF bgHover = st == CallBtn::Hangup ? kRedHover : kAccentHover;
		RECT all = { cr->left, cr->top, mr ? mr->right : cr->right, cr->bottom };
		Fill(dc, all, bg, Scale(8));
		if (enabled && g_hover == H_CALL)
			Fill(dc, { cr->left, cr->top, cr->right, cr->bottom }, bgHover, Scale(8));
		if (videoOk && g_hover == H_MENU)
			Fill(dc, *mr, bgHover, Scale(8));
		COLORREF fg = enabled ? RGB(255, 255, 255) : kDisabledText;
		std::wstring label = st == CallBtn::Hangup ? L"Auflegen" : st == CallBtn::Redial ? L"Wahlwiederholung" : L"Anruf";
		const wchar_t *glyph = st == CallBtn::Hangup ? L"\xE778" : L"\xE717";   // HangUp / Phone
		// Symbol + Text mittig
		SelectObject(dc, g_fButton);
		SIZE ts;
		GetTextExtentPoint32W(dc, label.c_str(), (int)label.size(), &ts);
		int gw = Scale(22), total = gw + ts.cx;
		int x0 = cr->left + (cr->right - cr->left - total) / 2;
		Text(dc, glyph, { x0, cr->top, x0 + gw, cr->bottom }, g_fIcon, fg, DT_SINGLELINE | DT_VCENTER | DT_LEFT);
		Text(dc, label, { x0 + gw, cr->top, cr->right, cr->bottom }, g_fButton, fg, DT_SINGLELINE | DT_VCENTER | DT_LEFT);
		if (mr && st != CallBtn::Hangup) {
			RECT sep = { mr->left, mr->top + Scale(8), mr->left + 1, mr->bottom - Scale(8) };
			Fill(dc, sep, enabled ? kAccentLine : kDisabledText);
			Text(dc, L"\xE714", *mr, g_fIcon, videoOk ? RGB(255, 255, 255) : kDisabledText,
			     DT_SINGLELINE | DT_VCENTER | DT_CENTER);   // Video (Kamera)
		}
		// Eigene Nummer und Status
		std::wstring own = g_settings.extensionNumber.empty() ? L"Keine Nebenstelle eingerichtet"
		                                                      : L"Eigene Nummer: " + W(g_settings.extensionNumber);
		RECT o = { pad, cr->bottom + Scale(14), CW() - pad, cr->bottom + Scale(34) };
		Text(dc, own, o, g_fSmall, kSub, DT_SINGLELINE | DT_CENTER | DT_END_ELLIPSIS);
		std::wstring status = InCall() ? L"Im Gespräch – Tasten senden DTMF"
		                    : DeskInCall() ? L"Tischtelefon im Gespräch – Tasten gehen ans Telefon"
		                    : g_settings.deskMode && DeskActive() ? L"Wählt über das Tischtelefon · " + W(g_sip.StatusText())
		                                                          : W(g_sip.StatusText());
		RegState reg = g_sip.reg();
		COLORREF dot = reg == RegState::Ok ? RGB(19, 161, 14) : reg == RegState::Failed ? kRed : RGB(234, 163, 0);
		RECT s = { pad + Scale(14), o.bottom, CW() - pad, o.bottom + Scale(20) };
		SelectObject(dc, g_fSmall);
		SIZE ss;
		GetTextExtentPoint32W(dc, status.c_str(), (int)status.size(), &ss);
		int sw = std::min<int>(ss.cx, s.right - s.left);
		int sx = (CW() - sw - Scale(14)) / 2;
		RECT dr = { sx, s.top + Scale(6), sx + Scale(8), s.top + Scale(14) };
		Fill(dc, dr, dot, Scale(8));
		Text(dc, status, { sx + Scale(14), s.top, sx + Scale(14) + sw, s.bottom }, g_fSmall, kSub, DT_SINGLELINE | DT_END_ELLIPSIS);
	}

	// Voicemail (umrandet)
	if (const RECT *v = AreaRect(H_VOICEMAIL)) {
		Fill(dc, *v, g_hover == H_VOICEMAIL ? kKeyHover : RGB(255, 255, 255), Scale(6));
		HPEN pen = CreatePen(PS_SOLID, 1, kLine);
		HGDIOBJ op = SelectObject(dc, pen), ob = SelectObject(dc, GetStockObject(NULL_BRUSH));
		RoundRect(dc, v->left, v->top, v->right, v->bottom, Scale(6), Scale(6));
		SelectObject(dc, op);
		SelectObject(dc, ob);
		DeleteObject(pen);
		Text(dc, L"Voicemail", *v, g_fButton, kText, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
	}

	BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
	SelectObject(dc, oldFont);
	SelectObject(dc, oldBmp);
	DeleteObject(bmp);
	DeleteDC(dc);
	EndPaint(h, &ps);
}

void Refresh()
{
	if (!g_pad)
		return;
	Layout();
	InvalidateRect(g_pad, nullptr, FALSE);
}

void Insert(const wchar_t *t)
{
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
	SendMessageW(g_edit, EM_REPLACESEL, FALSE, (LPARAM)t);
}

void Key(char k)
{
	wchar_t buf[2] = { (wchar_t)k, 0 };
	Insert(buf);
	if (InCall())
		g_sip.SendDtmf(k);
	else if (DeskInCall())
		DeskDigits(std::string(1, k));
}

void Dial(bool video)
{
	std::string n = EditText();
	if (NormalizeNumber(n).empty()) {
		n = RedialNumber();
		SetWindowTextW(g_edit, W(n).c_str());
		if (n.empty())
			return;
	}
	if (!g_sip.PlaceCall(n, video).empty())
		SetWindowTextW(g_edit, L"");
	Refresh();
}

void CallOrHangup()
{
	if (!InCall() && DeskInCall()) {
		DeskHangup();
		return;
	}
	if (InCall()) {
		for (auto &c : g_sip.calls())
			if (c.answered() && !c.heldLocal) {
				g_sip.Hangup(c.id);
				break;
			}
		return;
	}
	Dial(false);
}

void Backspace()
{
	int len = GetWindowTextLengthW(g_edit);
	if (len) {
		SendMessageW(g_edit, EM_SETSEL, len - 1, len);
		SendMessageW(g_edit, EM_REPLACESEL, FALSE, (LPARAM)L"");
	}
}

void Click(int id)
{
	switch (id) {
	case H_TAB_HISTORY: ShowHistory(); break;
	case H_TAB_MEDIA: ShowMedia(); break;
	case H_TAB_KOLLEGEN: ShowKollegen(); break;
	case H_TAB_CHAT: ShowChat(); break;
	case H_BACK: Backspace(); break;
	case H_CALL: if (CallButtonState() != CallBtn::Disabled) CallOrHangup(); break;
	case H_MENU: if (CallButtonState() == CallBtn::Call) Dial(true); break;   // Videoanruf
	case H_VOICEMAIL:
		if (!g_settings.voicemailNumber.empty())
			g_sip.PlaceCall(g_settings.voicemailNumber);
		break;
	default:
		if (id >= H_KEY0 && id < H_KEY0 + 12)
			Key(kKeys[id - H_KEY0]);
	}
	if (id != H_TAB_HISTORY && id != H_TAB_MEDIA && id != H_TAB_KOLLEGEN && id != H_TAB_CHAT)
		SetFocus(g_edit);
	Refresh();
}

// Ziffern im Eingabefeld: im Gespräch auch als DTMF senden; Änderungen färben den Anruf-Knopf um
WNDPROC g_editProc = nullptr;
LRESULT CALLBACK EditProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	if (msg == WM_CHAR && wp < 128 && wp && strchr(kKeys, (char)wp)) {
		if (InCall())
			g_sip.SendDtmf((char)wp);
		else if (DeskInCall())
			DeskDigits(std::string(1, (char)wp));
	}
	if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS)
		InvalidateRect(g_pad, &g_editLine, FALSE);
	return CallWindowProcW(g_editProc, h, msg, wp, lp);
}

bool LongPressKey(int id)
{
	return !InCall() && !DeskInCall() &&(id == H_KEY0 + 9 /* * */ || id == H_KEY0 + 10 /* 0 */);
}

LRESULT CALLBACK PadProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_PAINT:
		Paint(h);
		return 0;
	case WM_ERASEBKGND:
		return 1;
	case WM_CTLCOLOREDIT: {
		static HBRUSH bg = CreateSolidBrush(kBg);
		SetBkColor((HDC)wp, kBg);
		SetTextColor((HDC)wp, kText);
		return (LRESULT)bg;
	}
	case WM_COMMAND: {
		int id = LOWORD(wp);
		if (id == IDOK) { if (CallButtonState() != CallBtn::Disabled) CallOrHangup(); return 0; }
		if (id == IDCANCEL) { ShowWindow(h, SW_MINIMIZE); return 0; }
		if (id == ID_EDIT && HIWORD(wp) == EN_CHANGE) { Refresh(); return 0; }
		break;
	}
	case WM_MOUSEMOVE: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		int hov = HitTest(p);
		if (hov != g_hover) {
			g_hover = hov;
			InvalidateRect(h, nullptr, FALSE);
		}
		TRACKMOUSEEVENT t{ sizeof(t), TME_LEAVE, h, 0 };
		TrackMouseEvent(&t);
		return 0;
	}
	case WM_MOUSELEAVE:
		g_hover = H_NONE;
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_LBUTTONDOWN:
	case WM_LBUTTONDBLCLK: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		g_down = HitTest(p);
		g_longDone = false;
		if (g_down != H_NONE)
			SetCapture(h);
		if (LongPressKey(g_down))
			SetTimer(h, TIMER_LONG, 600, nullptr);
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	}
	case WM_TIMER:
		if (wp == TIMER_LONG) {
			KillTimer(h, TIMER_LONG);
			if (LongPressKey(g_down)) {
				Insert(L"+");
				g_longDone = true;
				Refresh();
			}
			return 0;
		}
		break;
	case WM_LBUTTONUP: {
		KillTimer(h, TIMER_LONG);
		// Erst merken: ReleaseCapture schickt WM_CAPTURECHANGED, das g_down zurücksetzt
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		int id = HitTest(p), down = g_down;
		g_down = H_NONE;
		ReleaseCapture();
		if (id == down && id != H_NONE && !g_longDone)
			Click(id);
		else
			SetFocus(g_edit);
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	}
	case WM_CAPTURECHANGED:
		KillTimer(h, TIMER_LONG);
		if (g_down != H_NONE) {
			g_down = H_NONE;
			InvalidateRect(h, nullptr, FALSE);
		}
		return 0;
	case WM_DPICHANGED: {
		auto *r = (RECT *)lp;
		SetWindowPos(h, nullptr, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE);
		MakeFonts();
		SendMessageW(g_edit, WM_SETFONT, (WPARAM)g_fEdit, TRUE);
		Refresh();
		return 0;
	}
	case WM_CLOSE:   // Taskleisten-Knopf bleibt: nur minimieren
		ShowWindow(h, SW_MINIMIZE);
		return 0;
	case WM_ACTIVATE:
		if (LOWORD(wp) != WA_INACTIVE) {
			MediaRefresh(false);   // Zahl neuer Nachrichten im Reiter
			Refresh();
			SetFocus(g_edit);
			return 0;
		}
		break;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.style = CS_DBLCLKS;
	wc.lpfnWndProc = PadProc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"CMEPhoneDialpad";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	RegisterClassExW(&wc);

	int dpi = (int)GetDpiForSystem();
	RECT r = { 0, 0, MulDiv(352, dpi, 96), MulDiv(520, dpi, 96) };   // breit genug für fünf Reiter
	DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
	AdjustWindowRectExForDpi(&r, style, FALSE, WS_EX_CONTROLPARENT, dpi);
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	int w = r.right - r.left, hgt = r.bottom - r.top;
	g_pad = CreateWindowExW(WS_EX_CONTROLPARENT | WS_EX_APPWINDOW, wc.lpszClassName, L"CME Phone", style,
	                        wa.right - w - MulDiv(24, dpi, 96), wa.bottom - hgt - MulDiv(190, dpi, 96), w, hgt, nullptr,
	                        nullptr, g_app.inst, nullptr);
	DWORD corner = 2;   // DWMWCP_ROUND (Windows 11)
	DwmSetWindowAttribute(g_pad, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &corner, sizeof(corner));
	MakeFonts();
	g_edit = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL, 0, 0, 10, 10, g_pad,
	                         (HMENU)ID_EDIT, g_app.inst, nullptr);
	SendMessageW(g_edit, WM_SETFONT, (WPARAM)g_fEdit, TRUE);
	SendMessageW(g_edit, EM_SETCUEBANNER, TRUE, (LPARAM)L"Nummer oder Adresse eingeben");
	g_editProc = (WNDPROC)SetWindowLongPtrW(g_edit, GWLP_WNDPROC, (LONG_PTR)EditProc);
	Layout();
}

} // namespace

void ShowDialpad(const std::string &number)
{
	if (!g_pad)
		Create();
	if (!number.empty())
		SetWindowTextW(g_edit, W(number).c_str());
	Refresh();
	ShowWindow(g_pad, IsIconic(g_pad) ? SW_RESTORE : SW_SHOWNORMAL);
	SetForegroundWindow(g_pad);
	SetFocus(g_edit);
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
}

// Beim Start: Fenster mit Taskleisten-Knopf, bei Autostart nur minimiert
void ShowDialpadAtStart(bool minimized)
{
	if (!g_pad)
		Create();
	Refresh();
	if (minimized)
		ShowWindow(g_pad, SW_SHOWMINNOACTIVE);
	else
		ShowDialpad();
}

void DialpadOnCallsChanged()
{
	if (g_pad && IsWindowVisible(g_pad))
		Refresh();
}
