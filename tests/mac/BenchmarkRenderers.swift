import SwiftUI

// Compiled only into the synthetic fixture, never into the installed app.
enum BenchmarkRenderer: String, CaseIterable, Sendable {
    case reference = "SwiftUI reference"
    case single = "Native single"
    case bounded = "Native bounded"
}
private struct BenchmarkRendererKey: EnvironmentKey {
    static let defaultValue = BenchmarkRenderer.bounded
}
extension EnvironmentValues {
    var benchmarkRenderer: BenchmarkRenderer {
        get { self[BenchmarkRendererKey.self] }
        set { self[BenchmarkRendererKey.self] = newValue }
    }
}
struct BenchmarkReferenceReply: View {
    let text: String
    var body: some View {
        LazyVStack(alignment: .leading, spacing: 5) {
            ForEach(LiveReplyBlock.split(text)) { block in
                BenchmarkReferenceBlock(block: block).equatable()
            }
        }
    }
}
private struct BenchmarkReferenceBlock: View, Equatable {
    let block: LiveReplyBlock
    var body: some View {
        Text(verbatim: block.displayedText).font(.system(size: 16))
            .foregroundStyle(Color(white: 0.83)).lineSpacing(5).textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}
