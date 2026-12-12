import SwiftUI
import AppKit

/// Only a deliberate click copies model output. It never runs the snippet.
struct ReplyCodeView: View {
    let code: ReplyCode
    @State private var copiedSource: String?
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(code.language ?? "Code").font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(AgentTheme.accent)
                Spacer(minLength: 12)
                Button {
                    let board = NSPasteboard.general
                    board.clearContents()
                    if board.setString(code.source, forType: .string) { copiedSource = code.source }
                } label: {
                    Label(copiedSource == code.source ? "Kopiert" : "Kopieren",
                          systemImage: copiedSource == code.source ? "checkmark" : "doc.on.doc")
                }.buttonStyle(.borderless).font(.system(size: 11))
                    .help("Nur den Code in die Zwischenablage kopieren")
                    .accessibilityLabel("Code kopieren")
            }.padding(.horizontal, 14).padding(.vertical, 10)
            Rectangle().fill(AgentTheme.line).frame(height: 1)
            ScrollView(.horizontal) {
                Text(code.source).font(.system(size: 13, design: .monospaced))
                    .foregroundStyle(Color(white: 0.9)).textSelection(.enabled)
                    .fixedSize(horizontal: true, vertical: false).padding(14)
            }
        }
        .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: AgentTheme.controlRadius))
        .overlay(RoundedRectangle(cornerRadius: AgentTheme.controlRadius)
            .stroke(contrast == .increased ? Color.white.opacity(0.45) : AgentTheme.line))
    }
}
