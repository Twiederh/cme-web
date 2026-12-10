// ui_dialpad.cpp – Wähltastatur (Strg+D). Im Gespräch schicken die Tasten DTMF.
// Leer + Anrufen wählt die zuletzt gewählte Nummer (wie am Mac).
#include "app.h"
#include "sip.h"

std::string HistoryLastNumber();   // ui_history.cpp

namespace {

HWND g_pad = nullptr, g_edit = nullptr, g_call = nullptr, g_status = nullptr;
enum { ID_EDIT = 10, ID_KEY0 = 100, ID_BACK = 200 };
const char *kKeys = "123456789*0#";

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

bool InCall()
{
	for (auto &c : g_sip.calls())
		if (c.answered() && !c.heldLocal)
			return true;
	return false;
}

void Refresh()
{
	if (!g_pad)
		return;
	bool call = InCall();
	SetWindowTextW(g_call, call ? L"Auflegen" : L"Anrufen");
	SetWindowTextW(g_status, W(call ? "Im Gespräch – Tasten senden DTMF" : g_sip.StatusText()).c_str());
}

void Key(char k)
{
	wchar_t buf[2] = { (wchar_t)k, 0 };
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
	SendMessageW(g_edit, EM_REPLACESEL, FALSE, (LPARAM)buf);
	if (InCall())
		g_sip.SendDtmf(k);
}

void CallOrHangup()
{
	if (InCall()) {
		for (auto &c : g_sip.calls())
			if (c.answered() && !c.heldLocal) {
				g_sip.Hangup(c.id);
				break;
			}
		return;
	}
	wchar_t buf[256];
	GetWindowTextW(g_edit, buf, 256);
	std::string n = U(buf);
	if (NormalizeNumber(n).empty()) {
		n = g_sip.lastDialed.empty() ? HistoryLastNumber() : g_sip.lastDialed;
		SetWindowTextW(g_edit, W(n).c_str());
		if (n.empty())
			return;
	}
	if (!g_sip.PlaceCall(n).empty()) {
		SetWindowTextW(g_edit, L"");
		ShowWindow(g_pad, SW_HIDE);
	}
}

// Ziffern im Eingabefeld: im Gespräch auch als DTMF senden
WNDPROC g_editProc = nullptr;
LRESULT CALLBACK EditProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	if (msg == WM_CHAR && InCall() && wp < 128 && strchr(kKeys, (char)wp))
		g_sip.SendDtmf((char)wp);
	return CallWindowProcW(g_editProc, h, msg, wp, lp);
}

LRESULT CALLBACK PadProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_COMMAND: {
		int id = LOWORD(wp);
		if (id == IDOK) { CallOrHangup(); return 0; }
		if (id == IDCANCEL) { ShowWindow(h, SW_HIDE); return 0; }
		if (id == ID_BACK) {
			int len = GetWindowTextLengthW(g_edit);
			if (len) {
				SendMessageW(g_edit, EM_SETSEL, len - 1, len);
				SendMessageW(g_edit, EM_REPLACESEL, FALSE, (LPARAM)L"");
			}
			return 0;
		}
		if (id >= ID_KEY0 && id < ID_KEY0 + 12) {
			Key(kKeys[id - ID_KEY0]);
			SetFocus(g_edit);
			return 0;
		}
		break;
	}
	case WM_CLOSE:
		ShowWindow(h, SW_HIDE);
		return 0;
	case WM_ACTIVATE:
		if (LOWORD(wp) != WA_INACTIVE)
			Refresh();
		break;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.lpfnWndProc = PadProc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"CMEPhoneDialpad";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
	RegisterClassExW(&wc);

	int kw = S(72), kh = S(44), gap = S(8), pad = S(14);
	int cw = 3 * kw + 2 * gap + 2 * pad;
	int ch = pad + S(36) + gap + 4 * (kh + gap) + S(40) + gap + S(20) + pad;
	RECT r = { 0, 0, cw, ch };
	DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
	AdjustWindowRectExForDpi(&r, style, FALSE, WS_EX_CONTROLPARENT, GetDpiForSystem());
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	int w = r.right - r.left, hgt = r.bottom - r.top;
	g_pad = CreateWindowExW(WS_EX_CONTROLPARENT, wc.lpszClassName, L"CME Phone – Wähltastatur", style,
	                        wa.right - w - S(24), wa.bottom - hgt - S(190), w, hgt, nullptr, nullptr, g_app.inst, nullptr);

	int y = pad;
	g_edit = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
	                         pad, y, cw - 2 * pad - S(44), S(36), g_pad, (HMENU)ID_EDIT, g_app.inst, nullptr);
	CreateWindowExW(0, L"BUTTON", L"⌫", WS_CHILD | WS_VISIBLE | WS_TABSTOP, cw - pad - S(40), y, S(40), S(36), g_pad,
	                (HMENU)ID_BACK, g_app.inst, nullptr);
	y += S(36) + gap;
	for (int i = 0; i < 12; i++) {
		wchar_t t[2] = { (wchar_t)kKeys[i], 0 };
		CreateWindowExW(0, L"BUTTON", t, WS_CHILD | WS_VISIBLE, pad + (i % 3) * (kw + gap), y + (i / 3) * (kh + gap), kw, kh,
		                g_pad, (HMENU)(INT_PTR)(ID_KEY0 + i), g_app.inst, nullptr);
	}
	y += 4 * (kh + gap);
	g_call = CreateWindowExW(0, L"BUTTON", L"Anrufen", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON, pad, y,
	                         cw - 2 * pad, S(40), g_pad, (HMENU)IDOK, g_app.inst, nullptr);
	y += S(40) + gap;
	g_status = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_ENDELLIPSIS, pad, y, cw - 2 * pad, S(20), g_pad,
	                           nullptr, g_app.inst, nullptr);
	SetDialogFont(g_pad);
	SendMessageW(g_edit, WM_SETFONT, (WPARAM)g_app.fontBig, TRUE);
	for (int i = 0; i < 12; i++)
		SendMessageW(GetDlgItem(g_pad, ID_KEY0 + i), WM_SETFONT, (WPARAM)g_app.fontBig, TRUE);
	SendMessageW(g_call, WM_SETFONT, (WPARAM)g_app.fontBold, TRUE);
	g_editProc = (WNDPROC)SetWindowLongPtrW(g_edit, GWLP_WNDPROC, (LONG_PTR)EditProc);
}

} // namespace

void ShowDialpad(const std::string &number)
{
	if (!g_pad)
		Create();
	if (!number.empty())
		SetWindowTextW(g_edit, W(number).c_str());
	Refresh();
	ShowWindow(g_pad, SW_SHOWNORMAL);
	SetForegroundWindow(g_pad);
	SetFocus(g_edit);
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
}

void DialpadOnCallsChanged()
{
	if (g_pad && IsWindowVisible(g_pad))
		Refresh();
}
