import SwiftUI
import AppKit

// A single selectable native text layout for the live reply. Completed replies
// still use the existing Markdown/code renderer. No embedded scroll view.
struct StreamingReplyText: NSViewRepresentable {
    let text: String
    func makeNSView(context: Context) -> StreamingTextView { StreamingTextView() }
    func updateNSView(_ view: StreamingTextView, context: Context) { view.replace(with: text) }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView: StreamingTextView, context: Context) -> CGSize? {
        guard let width = proposal.width, width.isFinite, width > 0 else { return nil }
        return CGSize(width: width, height: nsView.measuredHeight(width: width))
    }
}

@MainActor
final class StreamingTextView: NSTextView {
    private var measuredWidth: CGFloat?
    private var cachedHeight: CGFloat = 0
    private let liveAttributes: [NSAttributedString.Key: Any]

    init() {
        let storage = NSTextStorage()
        let layout = NSLayoutManager()
        let container = NSTextContainer(size: NSSize(width: 640, height: CGFloat.greatestFiniteMagnitude))
        storage.addLayoutManager(layout)
        layout.addTextContainer(container)
        container.lineFragmentPadding = 0
        container.widthTracksTextView = false
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = 5
        liveAttributes = [.font: NSFont.systemFont(ofSize: 16),
                          .foregroundColor: NSColor(white: 0.83, alpha: 1),
                          .paragraphStyle: paragraph]
        super.init(frame: .zero, textContainer: container)
        isEditable = false
        isSelectable = true
        isRichText = false
        importsGraphics = false
        allowsUndo = false
        drawsBackground = false
        textContainerInset = .zero
        isHorizontallyResizable = false
        // SwiftUI's sizeThatFits owns the frame. AppKit must not resize it a
        // second time while text storage is sending layout notifications.
        isVerticallyResizable = false
        setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    }
    required init?(coder: NSCoder) { nil }

    func replace(with text: String) {
        guard !string.utf8.elementsEqual(text.utf8) else { return }
        let previous = string as NSString
        let incoming = text as NSString
        let ranges = selectedRanges
        if incoming.length >= previous.length && incoming.substring(to: previous.length).utf16.elementsEqual(string.utf16) {
            textStorage?.append(NSAttributedString(string: incoming.substring(from: previous.length), attributes: liveAttributes))
        } else {
            textStorage?.setAttributedString(NSAttributedString(string: text, attributes: liveAttributes))
        }
        let validRanges = ranges.filter { NSMaxRange($0.rangeValue) <= incoming.length }
        let desiredRanges = validRanges.isEmpty ? [NSValue(range: NSRange(location: 0, length: 0))] : validRanges
        if selectedRanges != desiredRanges { selectedRanges = desiredRanges }
        measuredWidth = nil
        invalidateIntrinsicContentSize()
    }

    func measuredHeight(width: CGFloat) -> CGFloat {
        if measuredWidth == width { return cachedHeight }
        guard let layoutManager, let textContainer else { return 0 }
        textContainer.size = NSSize(width: width, height: CGFloat.greatestFiniteMagnitude)
        layoutManager.ensureLayout(for: textContainer)
        let rect = layoutManager.usedRect(for: textContainer)
        cachedHeight = ceil(max(20, max(rect.maxY, layoutManager.extraLineFragmentRect.maxY)))
        measuredWidth = width
        return cachedHeight
    }
}
