// ui_video.cpp – Videofenster: Bild der Gegenstelle, eigene Kamera klein unten rechts (gespiegelt), Leiste mit
// Video an/aus, Vollbild, Auflegen. Öffnet sich mit dem ersten Bild der Gegenstelle; Schließen blendet es für
// dieses Gespräch aus (wieder öffnen über „Video“ im Anruf-Fenster).
//
// Die Bilder kommen aus dem Kamera- bzw. baresip-Thread (cmesip_video_h). Dort nur nach BGRA wandeln und unter
// einer Sperre ablegen; gezeichnet wird im Hauptthread (höchstens eine Nachricht unterwegs).
#include "app.h"
#include "sip.h"
#include "cmesip.h"
#include <dwmapi.h>
#include <windowsx.h>
#include <algorithm>
#include <atomic>
#include <mutex>

namespace {

struct Image {
	std::vector<uint32_t> px;   // BGRA, oben nach unten
	int w = 0, h = 0;
	DWORD time = 0;             // GetTickCount beim letzten Bild
};

std::mutex g_mx;
Image g_remote, g_local;
std::atomic<bool> g_posted{ false };

HWND g_win = nullptr;
std::string g_callId;           // Gespräch, zu dem das Fenster gehört
std::string g_dismissed;        // für dieses Gespräch vom Benutzer geschlossen
bool g_full = false;
WINDOWPLACEMENT g_place{ sizeof(g_place) };
LONG_PTR g_style = 0;

enum { B_VIDEO = 1, B_FULL, B_HANGUP };
struct Button { int id; std::wstring label; COLORREF color; RECT rc; };
std::vector<Button> g_buttons;
int g_hover = 0;

const COLORREF kGray = RGB(70, 72, 78), kRed = RGB(222, 60, 60);

inline uint8_t Clamp(int v) { return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v); }

// NV12 (BT.601, eingeschränkter Bereich) -> BGRA; step 2 = halbe Größe (Vorschau)
void Convert(const cmesip_frame *f, Image &img, int step)
{
	int w = (int)f->width / step, h = (int)f->height / step;
	img.px.resize((size_t)w * h);
	img.w = w;
	img.h = h;
	for (int r = 0; r < h; r++) {
		const uint8_t *y = f->y + (size_t)(r * step) * f->y_stride;
		const uint8_t *uv = f->uv + (size_t)((r * step) / 2) * f->uv_stride;
		uint32_t *o = img.px.data() + (size_t)r * w;
		for (int c = 0; c < w; c++) {
			int x = c * step;
			int cy = 298 * (y[x] - 16);
			int d = uv[(x & ~1)] - 128, e = uv[(x & ~1) + 1] - 128;
			uint8_t R = Clamp((cy + 409 * e + 128) >> 8);
			uint8_t G = Clamp((cy - 100 * d - 208 * e + 128) >> 8);
			uint8_t B = Clamp((cy + 516 * d + 128) >> 8);
			o[c] = (uint32_t)B | ((uint32_t)G << 8) | ((uint32_t)R << 16);
		}
	}
	img.time = GetTickCount();
}

const Call *VideoCall()
{
	for (auto &c : g_sip.calls())
		if (c.answered() && c.video && !c.heldLocal)
			return &c;
	return nullptr;
}

int Scale(int v) { return MulDiv(v, g_win ? (int)GetDpiForWindow(g_win) : 96, 96); }

void Layout()
{
	g_buttons.clear();
	const Call *c = g_sip.find(g_callId);
	g_buttons.push_back({ B_VIDEO, c && c->video ? L"Video beenden" : L"Video starten", kGray, {} });
	g_buttons.push_back({ B_FULL, g_full ? L"Vollbild beenden" : L"Vollbild", kGray, {} });
	g_buttons.push_back({ B_HANGUP, L"Auflegen", kRed, {} });
	RECT rc;
	GetClientRect(g_win, &rc);
	int bw = Scale(130), bh = Scale(36), gap = Scale(10), n = (int)g_buttons.size();
	int x = (rc.right - n * bw - (n - 1) * gap) / 2, y = rc.bottom - Scale(14) - bh;
	for (auto &b : g_buttons) {
		b.rc = { x, y, x + bw, y + bh };
		x += bw + gap;
	}
}

void DrawImage(HDC dc, const Image &img, RECT dst, bool mirror)
{
	if (img.px.empty())
		return;
	BITMAPINFO bi{};
	bi.bmiHeader.biSize = sizeof(bi.bmiHeader);
	bi.bmiHeader.biWidth = img.w;
	bi.bmiHeader.biHeight = -img.h;   // oben nach unten
	bi.bmiHeader.biPlanes = 1;
	bi.bmiHeader.biBitCount = 32;
	bi.bmiHeader.biCompression = BI_RGB;
	int dw = dst.right - dst.left, dh = dst.bottom - dst.top;
	SetStretchBltMode(dc, HALFTONE);
	SetBrushOrgEx(dc, 0, 0, nullptr);
	if (mirror)
		StretchDIBits(dc, dst.right - 1, dst.top, -dw, dh, 0, 0, img.w, img.h, img.px.data(), &bi, DIB_RGB_COLORS, SRCCOPY);
	else
		StretchDIBits(dc, dst.left, dst.top, dw, dh, 0, 0, img.w, img.h, img.px.data(), &bi, DIB_RGB_COLORS, SRCCOPY);
}

// Seitenverhältnis erhalten, im Rechteck zentriert
RECT Fit(int w, int h, RECT box)
{
	int bw = box.right - box.left, bh = box.bottom - box.top;
	if (w <= 0 || h <= 0 || bw <= 0 || bh <= 0)
		return box;
	int dw = bw, dh = (int)((long long)bw * h / w);
	if (dh > bh) {
		dh = bh;
		dw = (int)((long long)bh * w / h);
	}
	int x = box.left + (bw - dw) / 2, y = box.top + (bh - dh) / 2;
	return { x, y, x + dw, y + dh };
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
	FillRect(dc, &rc, (HBRUSH)GetStockObject(BLACK_BRUSH));
	SetBkMode(dc, TRANSPARENT);
	int dpi = (int)GetDpiForWindow(h);
	HFONT font = CreateFontW(-MulDiv(10, dpi, 72), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HGDIOBJ oldFont = SelectObject(dc, font);

	DWORD now = GetTickCount();
	{
		std::lock_guard<std::mutex> l(g_mx);
		bool remoteLive = !g_remote.px.empty() && now - g_remote.time < 3000;
		if (remoteLive) {
			DrawImage(dc, g_remote, Fit(g_remote.w, g_remote.h, rc), false);
		} else {
			SetTextColor(dc, RGB(200, 200, 200));
			RECT t = rc;
			t.bottom -= Scale(60);
			DrawTextW(dc, L"Warte auf das Bild der Gegenstelle …", -1, &t, DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_NOPREFIX);
		}
		if (!g_local.px.empty() && now - g_local.time < 3000) {
			int pw = std::max(Scale(120), (int)(rc.right / 4));
			int ph = (int)((long long)pw * g_local.h / std::max(1, g_local.w));
			int m = Scale(14);
			RECT p = { rc.right - m - pw, rc.bottom - Scale(64) - ph, rc.right - m, rc.bottom - Scale(64) };
			HBRUSH frame = CreateSolidBrush(RGB(90, 90, 96));
			RECT fr = { p.left - 1, p.top - 1, p.right + 1, p.bottom + 1 };
			FrameRect(dc, &fr, frame);
			DeleteObject(frame);
			DrawImage(dc, g_local, p, true);
		}
	}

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
	SelectObject(dc, oldFont);
	DeleteObject(font);
	SelectObject(dc, oldBmp);
	DeleteObject(bmp);
	DeleteDC(dc);
	EndPaint(h, &ps);
}

void SetFull(bool on)
{
	if (on == g_full)
		return;
	g_full = on;
	if (on) {
		GetWindowPlacement(g_win, &g_place);
		g_style = GetWindowLongPtrW(g_win, GWL_STYLE);
		MONITORINFO mi{ sizeof(mi) };
		GetMonitorInfoW(MonitorFromWindow(g_win, MONITOR_DEFAULTTONEAREST), &mi);
		SetWindowLongPtrW(g_win, GWL_STYLE, (g_style & ~WS_OVERLAPPEDWINDOW) | WS_POPUP);
		SetWindowPos(g_win, HWND_TOP, mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right - mi.rcMonitor.left,
		             mi.rcMonitor.bottom - mi.rcMonitor.top, SWP_FRAMECHANGED | SWP_NOOWNERZORDER);
	} else {
		SetWindowLongPtrW(g_win, GWL_STYLE, g_style);
		SetWindowPlacement(g_win, &g_place);
		SetWindowPos(g_win, nullptr, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED);
	}
	Layout();
	InvalidateRect(g_win, nullptr, FALSE);
}

void Click(int id)
{
	switch (id) {
	case B_VIDEO:
		if (const Call *c = g_sip.find(g_callId))
			g_sip.SetVideo(g_callId, !c->video);
		break;
	case B_FULL:
		SetFull(!g_full);
		break;
	case B_HANGUP:
		g_sip.Hangup(g_callId);
		break;
	}
}

void Hide()
{
	if (!g_win)
		return;
	SetFull(false);
	ShowWindow(g_win, SW_HIDE);
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_PAINT:
		Paint(h);
		return 0;
	case WM_ERASEBKGND:
		return 1;
	case WM_SIZE:
		Layout();
		InvalidateRect(h, nullptr, FALSE);
		return 0;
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
	case WM_LBUTTONDBLCLK:
		SetFull(!g_full);
		return 0;
	case WM_KEYDOWN:
		if (wp == VK_ESCAPE && g_full) {
			SetFull(false);
			return 0;
		}
		if (wp == VK_F11) {
			SetFull(!g_full);
			return 0;
		}
		break;
	case WM_TIMER:   // „Warte auf Bild“ bzw. eingefrorene Vorschau nach 3 s
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_CLOSE:
		g_dismissed = g_callId;
		Hide();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.style = CS_DBLCLKS;
	wc.lpfnWndProc = Proc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"CMEPhoneVideo";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	RegisterClassExW(&wc);
	int dpi = (int)GetDpiForSystem();
	int w = MulDiv(720, dpi, 96), h = MulDiv(480, dpi, 96);
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	g_win = CreateWindowExW(0, wc.lpszClassName, L"CME Phone – Video", WS_OVERLAPPEDWINDOW, wa.right - w - MulDiv(24, dpi, 96),
	                        wa.bottom - h - MulDiv(190, dpi, 96), w, h, nullptr, nullptr, g_app.inst, nullptr);
	BOOL dark = TRUE;
	DwmSetWindowAttribute(g_win, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
	SetTimer(g_win, 1, 1000, nullptr);
}

void Show(const Call &c)
{
	if (!g_win)
		Create();
	g_callId = c.id;
	std::wstring who = W(c.name.empty() ? c.remoteURI : c.name);
	SetWindowTextW(g_win, (L"CME Phone – Video: " + who).c_str());
	Layout();
	if (!IsWindowVisible(g_win)) {
		ShowWindow(g_win, SW_SHOWNORMAL);
		SetForegroundWindow(g_win);
	}
	InvalidateRect(g_win, nullptr, FALSE);
}

// Im Hauptthread: neues Bild liegt bereit
void OnFramePosted()
{
	g_posted = false;
	const Call *c = VideoCall();
	if (!c)
		return;
	bool remote;
	{
		std::lock_guard<std::mutex> l(g_mx);
		remote = !g_remote.px.empty() && GetTickCount() - g_remote.time < 1000;
	}
	if (remote && g_dismissed != c->id && (!g_win || !IsWindowVisible(g_win)))
		Show(*c);
	if (g_win && IsWindowVisible(g_win))
		InvalidateRect(g_win, nullptr, FALSE);
}

} // namespace

// cmesip_video_h: aus dem Kamera- bzw. baresip-Thread
void VideoOnFrame(bool remote, void *pixelBuffer, void *)
{
	auto *f = (const cmesip_frame *)pixelBuffer;
	if (!f || !f->y || !f->uv || f->width < 2 || f->height < 2)
		return;
	{
		std::lock_guard<std::mutex> l(g_mx);
		Convert(f, remote ? g_remote : g_local, remote ? 1 : 2);
	}
	if (!g_posted.exchange(true))
		RunOnMain([] { OnFramePosted(); });
}

void VideoOnCallsChanged()
{
	const Call *c = VideoCall();
	if (!c) {
		// Gespräch ohne Video bzw. beendet: Fenster zu, alte Bilder weg
		const Call *cur = g_sip.find(g_callId);
		if (!cur || !cur->answered()) {
			Hide();
			std::lock_guard<std::mutex> l(g_mx);
			g_remote = Image();
			g_local = Image();
		} else if (g_win && IsWindowVisible(g_win)) {
			Layout();   // „Video starten“ anbieten
			InvalidateRect(g_win, nullptr, FALSE);
		}
		return;
	}
	if (c->id != g_callId) {
		std::lock_guard<std::mutex> l(g_mx);
		g_remote = Image();
	}
	if (g_win && IsWindowVisible(g_win))
		Show(*c);
}

void ShowVideo()
{
	const Call *c = VideoCall();
	if (!c) {
		for (auto &x : g_sip.calls())
			if (x.answered() && !x.heldLocal)
				c = &x;
	}
	if (!c)
		return;
	g_dismissed.clear();
	Show(*c);
}
