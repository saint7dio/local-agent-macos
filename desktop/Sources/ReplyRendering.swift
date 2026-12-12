import Foundation

struct ReplyCode: Equatable {
    let language: String?
    let source: String
}

struct ReplySection: Identifiable, Equatable {
    enum Content: Equatable {
        case prose(AttributedString)
        case code(ReplyCode)
    }
    let id: Int
    let content: Content
}

final class RenderedReply: NSObject {
    let sections: [ReplySection]
    init(text: String) {
        var result: [ReplySection] = []
        var prose = ""
        var source = ""
        var language: String?
        var fenceLength: Int?
        func flushProse() {
            guard !prose.isEmpty else { return }
            let formatted = (try? AttributedString(markdown: prose,
                options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(prose)
            result.append(ReplySection(id: result.count, content: .prose(formatted)))
            prose = ""
        }
        // Keep original line endings and indentation in copied code. Inline backticks
        // and shorter nested fences are data, never executable markup.
        var cursor = text.startIndex
        while cursor < text.endIndex {
            let end = text[cursor...].firstIndex(where: { $0.isNewline })
            let next = end.map { text.index(after: $0) } ?? text.endIndex
            let line = String(text[cursor..<(end ?? text.endIndex)])
            let rawLine = String(text[cursor..<next])
            let indent = line.prefix(while: { $0 == " " }).count
            let candidate = line.dropFirst(indent)
            let ticks = candidate.prefix(while: { $0 == "`" }).count
            let remainder = candidate.dropFirst(ticks).trimmingCharacters(in: .whitespaces)
            if let length = fenceLength {
                if indent <= 3 && ticks >= length && remainder.isEmpty {
                    result.append(ReplySection(id: result.count, content: .code(ReplyCode(language: language, source: source))))
                    source = ""; language = nil; fenceLength = nil
                } else { source += rawLine }
            } else if indent <= 3 && ticks >= 3 && !remainder.contains("`") {
                flushProse()
                fenceLength = ticks
                let token = remainder.split(whereSeparator: { $0.isWhitespace }).first.map(String.init)
                language = token.flatMap { value in
                    value.count <= 32 && value.unicodeScalars.allSatisfy {
                        CharacterSet.alphanumerics.contains($0) || "+#._-".unicodeScalars.contains($0)
                    } ? value : nil
                }
            } else { prose += rawLine }
            cursor = next
        }
        if fenceLength != nil {
            result.append(ReplySection(id: result.count, content: .code(ReplyCode(language: language, source: source))))
        } else { flushProse() }
        sections = result
    }
}

// Parsed text only: no views, geometry, callbacks, files or network access.
// NSCache can discard entries at any time; source text remains authoritative.
@MainActor
final class ReplyRenderCache {
    static let shared = ReplyRenderCache()
    private let cache = NSCache<NSString, RenderedReply>()
    init() {
        cache.countLimit = 64
        cache.totalCostLimit = 4 * 1024 * 1024
    }
    func document(for text: String) -> RenderedReply {
        let key = text as NSString
        if let cached = cache.object(forKey: key) { return cached }
        let document = RenderedReply(text: text)
        // Large one-off results must not evict the working conversation.
        let bytes = text.utf8.count
        if bytes <= 128 * 1024 {
            cache.setObject(document, forKey: key,
                cost: bytes * 8 + document.sections.count * 128)
        }
        return document
    }
    func removeAll() { cache.removeAllObjects() }
}
