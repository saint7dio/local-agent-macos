import SwiftUI
import AppKit

enum WindowLayout {
    static let minimum = CGSize(width: 900, height: 600)

    static func fitted(_ requested: CGSize, maximum: CGSize) -> CGSize {
        CGSize(width: min(max(minimum.width, requested.width), max(minimum.width, maximum.width)),
               height: min(max(minimum.height, requested.height), max(minimum.height, maximum.height)))
    }
}

/// Only the small window menu observes resize events, not the workspace model.
@MainActor final class WindowLayoutState: ObservableObject {
    @Published private(set) var size = CGSize.zero
    func update(_ window: NSWindow) {
        let next = window.contentView?.bounds.size ?? .zero
        if size != next { size = next }
    }
    var label: String { "\(Int(size.width.rounded())) × \(Int(size.height.rounded())) Punkte" }
}

struct WindowSizeMenu: View {
    @ObservedObject var layout: WindowLayoutState
    let resize: (CGSize) -> Void
    var body: some View {
        Menu("Fenstergröße") {
            Text("Inhalt: " + layout.label)
            Divider()
            Button("Kompakt · 900 × 600") { resize(WindowLayout.minimum) }
            Button("Standard · 1200 × 800") { resize(CGSize(width: 1200, height: 800)) }
            Button("Breit · 1440 × 900") { resize(CGSize(width: 1440, height: 900)) }
        }
    }
}
