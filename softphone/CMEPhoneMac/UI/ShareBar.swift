import SwiftUI
import AppKit
import Combine

/// Anordnung beim Bildschirmteilen: Leiste oben (Knöpfe, Video ausklappbar) oder Videofenster klein rechts unten
/// über dem Toast. Einstellbar in den Einstellungen und direkt in der Leiste bzw. im Toast.
enum ShareLayout: String, CaseIterable, Identifiable {
    case bar, corner
    var id: String { rawValue }
    var title: String { self == .bar ? "Leiste oben" : "Fenster rechts unten" }
}

@MainActor
final class ShareBarController: ObservableObject {
    static let shared = ShareBarController()

    @Published var layout: ShareLayout {
        didSet { UserDefaults.standard.set(layout.rawValue, forKey: "shareLayout"); apply() }
    }
    /// Videobild unter der Leiste ausgeklappt
    @Published var expanded: Bool {
        didSet { UserDefaults.standard.set(expanded, forKey: "shareBarExpanded"); resize(animate: true) }
    }

    private var panel: NSPanel?
    private var sub: AnyCancellable?

    static let width: CGFloat = 480
    static let barHeight: CGFloat = 52
    static var videoHeight: CGFloat { width * 9 / 16 }

    private init() {
        layout = ShareLayout(rawValue: UserDefaults.standard.string(forKey: "shareLayout") ?? "") ?? .bar
        expanded = UserDefaults.standard.bool(forKey: "shareBarExpanded")
        sub = ScreenShare.shared.$callId.removeDuplicates().sink { [weak self] _ in
            // nach dem Setzen auswerten (sink kommt vor der Zuweisung)
            DispatchQueue.main.async { self?.apply() }
        }
    }

    private func apply() {
        let sharing = ScreenShare.shared.callId != nil
        let bar = sharing && layout == .bar
        ToastController.shared.suppressActive = bar
        VideoWindowController.shared.shareChanged(sharing: sharing, corner: layout == .corner)
        if bar { present() } else { panel?.orderOut(nil); panel?.contentView = nil }
    }

    private var height: CGFloat { Self.barHeight + (expanded ? Self.videoHeight + 6 : 0) }

    private func present() {
        if panel == nil {
            let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: Self.barHeight),
                            styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
            p.isFloatingPanel = true
            p.level = .statusBar
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            p.backgroundColor = .clear
            p.isOpaque = false
            p.hasShadow = true
            p.hidesOnDeactivate = false
            panel = p
        }
        guard let panel else { return }
        if panel.contentView == nil {
            let host = NSHostingView(rootView: ShareBarView().environmentObject(self)
                .environmentObject(ToastController.shared))
            panel.contentView = host
        }
        if !panel.isVisible, let f = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame {
            panel.setFrame(NSRect(x: f.midX - Self.width / 2, y: f.maxY - 8 - height, width: Self.width, height: height),
                           display: true)
        } else {
            resize(animate: false)
        }
        panel.orderFrontRegardless()
    }

    /// oben verankert wachsen/schrumpfen
    private func resize(animate: Bool) {
        guard let panel, panel.isVisible else { return }
        var fr = panel.frame
        fr.origin.y = fr.maxY - height
        fr.size.height = height
        panel.setFrame(fr, display: true, animate: animate)
    }
}

private struct ShareBarView: View {
    @EnvironmentObject private var bar: ShareBarController
    @EnvironmentObject private var toast: ToastController
    @ObservedObject private var sip = SIPManager.shared
    @ObservedObject private var screen = ScreenShare.shared

    var body: some View {
        VStack(spacing: 6) {
            TimelineView(.periodic(from: .now, by: 1)) { ctx in
                HStack(spacing: 8) {
                    Circle().fill(.red).frame(width: 8, height: 8)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(title).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                        Text(subtitle(ctx.date)).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 6)
                    RoundKey(symbol: sip.micMuted ? "mic.slash.fill" : "mic.fill",
                             color: sip.micMuted ? .orange : Color(white: 0.5),
                             help: sip.micMuted ? "Mikrofon wieder einschalten" : "Stummschalten (Mikrofon aus)",
                             size: 32) { sip.setMuted(!sip.micMuted) }
                    RoundKey(symbol: bar.expanded ? "chevron.up" : "video.fill", color: Color(white: 0.5),
                             help: bar.expanded ? "Videobild einklappen" : "Videobild ausklappen", size: 32) {
                        bar.expanded.toggle()
                    }
                    RoundKey(symbol: "rectangle.inset.bottomright.filled", color: Color(white: 0.5),
                             help: "Stattdessen Videofenster rechts unten mit Toast", size: 32) { bar.layout = .corner }
                    RoundKey(symbol: "rectangle.on.rectangle.slash", color: .blue,
                             help: "Bildschirmfreigabe beenden (wieder Kamera)", size: 32) { screen.stop() }
                    RoundKey(symbol: "phone.down.fill", color: .red, help: "Auflegen", size: 32) { toast.hangup() }
                }
                .padding(.horizontal, 12)
                .frame(height: ShareBarController.barHeight)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(.ultraThinMaterial)
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(white: 0.28).opacity(0.72)))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.white.opacity(0.12)))
                        .overlay(WindowDragArea())
                )
            }
            if bar.expanded {
                ZStack(alignment: .bottomTrailing) {
                    NativeVideoView(role: .remote)
                    NativeVideoView(role: .preview)
                        .frame(width: 120, height: 68)
                        .clipShape(RoundedRectangle(cornerRadius: 5))
                        .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(.white.opacity(0.3)))
                        .padding(8)
                }
                .frame(width: ShareBarController.width, height: ShareBarController.videoHeight)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
        }
        .frame(width: ShareBarController.width, alignment: .top)
        .frame(maxHeight: .infinity, alignment: .top)
        .environment(\.colorScheme, .dark)
        .foregroundStyle(.white)
    }

    private var title: String {
        guard let t = toast.toast else { return "Bildschirm wird geteilt" }
        return t.name.isEmpty ? t.number : t.name
    }

    private func subtitle(_ now: Date) -> String {
        var s = "Bildschirm wird geteilt"
        if let since = toast.toast?.since {
            let d = Int(now.timeIntervalSince(since))
            s += String(format: " · %d:%02d", d / 60, d % 60)
        }
        return s
    }
}
