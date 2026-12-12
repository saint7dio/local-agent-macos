import SwiftUI

struct LiveReplyBlock: Identifiable, Equatable {
    // Stable ordinal within an append-only reply; completed blocks retain ID
    // and content when the tail grows. It is not a hash of changing text.
    let id: Int
    let text: String
    let isTail: Bool
    static let maximumCharacters = 2048
    static let spacing: CGFloat = 5
    static func split(_ text: String) -> [LiveReplyBlock] {
        guard !text.isEmpty else { return [] }
        var chunks: [String] = []; var start = text.startIndex; var lines = 0; var characters = 0
        for index in text.indices {
            let character = text[index]
            characters += 1
            if character.isNewline { lines += 1 }
            // Close only using already-received characters: append-only output
            // cannot move an earlier boundary. Prefer whitespace for paragraphs,
            // with a hard grapheme-count limit for unbroken URLs/code/tokens.
            if lines == 16 || characters == maximumCharacters ||
                (characters >= 1536 && character.isWhitespace) {
                let end = text.index(after: index)
                chunks.append(String(text[start..<end])); start = end; lines = 0; characters = 0
            }
        }
        if start < text.endIndex { chunks.append(String(text[start...])) }
        return chunks.enumerated().map { LiveReplyBlock(id: $0.offset, text: $0.element, isTail: $0.offset == chunks.count - 1) }
    }
    var displayedText: String {
        // The stack supplies the line boundary between blocks. Keep the final
        // trailing newline in the tail, and all raw bytes in the model.
        !isTail && text.last?.isNewline == true ? String(text.dropLast()) : text
    }
}

struct LiveReplyText: View {
    let text: String
    #if STREAMING_BENCHMARK
    @Environment(\.benchmarkRenderer) private var benchmarkRenderer
    #endif
    var body: some View {
        #if STREAMING_BENCHMARK
        switch benchmarkRenderer {
        case .reference: BenchmarkReferenceReply(text: text)
        case .single: StreamingReplyText(text: text).frame(maxWidth: .infinity, alignment: .leading)
        case .bounded: nativeBlocks
        }
        #else
        nativeBlocks
        #endif
    }
    private var nativeBlocks: some View {
        LazyVStack(alignment: .leading, spacing: LiveReplyBlock.spacing) {
            ForEach(LiveReplyBlock.split(text)) { block in
                LiveReplyBlockView(block: block).equatable()
            }
        }
    }
}

private struct LiveReplyBlockView: View, Equatable {
    let block: LiveReplyBlock
    var body: some View {
        StreamingReplyText(text: block.displayedText)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}
