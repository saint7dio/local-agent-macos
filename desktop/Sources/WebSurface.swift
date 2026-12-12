import SwiftUI
@preconcurrency import WebKit

// No remote origin, native command bridge or arbitrary URL restoration.
enum SurfaceKind: String, CaseIterable {
    case coding, review
    var title: String { self == .coding ? "Coding" : "Review" }
    var symbol: String { self == .coding ? "chevron.left.forwardslash.chevron.right" : "doc.text.magnifyingglass" }
    var url: URL { URL(string: self == .coding ? "http://127.0.0.1:7860/" : "http://127.0.0.1:11436/review")! }
    static func matching(_ url: URL) -> SurfaceKind? {
        guard url.scheme == "http", url.host == "127.0.0.1", url.user == nil, url.password == nil else { return nil }
        if url.port == 7860 { return .coding }
        if url.port == 11436 && url.path == "/review" { return .review }
        return nil
    }
}

@MainActor
final class WebSurface: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    let kind: SurfaceKind
    @Published var webView: WKWebView?
    @Published var failure: String?
    private var preparing = false
    var select: ((SurfaceKind) -> Void)?

    init(_ kind: SurfaceKind) { self.kind = kind }

    func prepare() async {
        guard webView == nil, !preparing else { return }
        preparing = true
        defer { preparing = false }
        do {
            let rules = #"[{"trigger":{"url-filter":".*"},"action":{"type":"block"}},{"trigger":{"url-filter":"^http://127\\.0\\.0\\.1:7860/"},"action":{"type":"ignore-previous-rules"}},{"trigger":{"url-filter":"^ws://127\\.0\\.0\\.1:7860/"},"action":{"type":"ignore-previous-rules"}},{"trigger":{"url-filter":"^http://127\\.0\\.0\\.1:11436/review([?].*)?$"},"action":{"type":"ignore-previous-rules"}}]"#
            let rule: WKContentRuleList = try await withCheckedThrowingContinuation { continuation in
                WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "LocalAgentLoopback-v1", encodedContentRuleList: rules) { value, error in
                    if let value { continuation.resume(returning: value) }
                    else { continuation.resume(throwing: error ?? URLError(.cannotLoadFromNetwork)) }
                }
            }
            let configuration = WKWebViewConfiguration()
            configuration.websiteDataStore = .default()
            configuration.userContentController.add(rule)
            guard let cssURL = Bundle.main.url(forResource: "apple", withExtension: "css") else { throw URLError(.fileDoesNotExist) }
            let css = try String(contentsOf: cssURL, encoding: .utf8)
            let data = try JSONSerialization.data(withJSONObject: [css])
            let json = String(decoding: data, as: UTF8.self)
            let script = """
            if (location.origin === 'http://127.0.0.1:7860' ||
                (location.origin === 'http://127.0.0.1:11436' && location.pathname === '/review')) {
                const sheet = document.createElement('style');
                sheet.id = 'local-agent-theme'; sheet.textContent = \(json)[0];
                document.documentElement.appendChild(sheet);
            }
            """
            configuration.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentEnd, forMainFrameOnly: true, in: .defaultClient))
            let view = WKWebView(frame: .zero, configuration: configuration)
            view.navigationDelegate = self
            view.uiDelegate = self
            view.underPageBackgroundColor = NSColor(calibratedWhite: 0.04, alpha: 1)
            view.allowsBackForwardNavigationGestures = false
            webView = view
            view.load(URLRequest(url: kind.url))
        } catch {
            failure = "Die geschützte Webansicht konnte nicht vorbereitet werden. \(error.localizedDescription)"
        }
    }

    func reload() { failure = nil; webView?.reload() }
    func accessibilityChanged() {
        let workspace = NSWorkspace.shared
        let script = """
        document.documentElement.classList.toggle('reduce-transparency', \(workspace.accessibilityDisplayShouldReduceTransparency));
        document.documentElement.classList.toggle('increase-contrast', \(workspace.accessibilityDisplayShouldIncreaseContrast));
        document.documentElement.classList.toggle('reduce-motion', \(workspace.accessibilityDisplayShouldReduceMotion));
        """
        webView?.evaluateJavaScript(script, in: nil, in: .defaultClient, completionHandler: nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = navigationAction.request.url else { return .cancel }
        if let destination = SurfaceKind.matching(url) {
            if destination == kind { return .allow }
            select?(destination)
            return .cancel
        }
        if navigationAction.navigationType == .linkActivated && url.scheme == "https" {
            NSWorkspace.shared.open(url)
        }
        return .cancel
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        navigationResponse.canShowMIMEType ? .allow : .cancel
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        failure = nil
        accessibilityChanged()
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { failure = "Die lokale Oberfläche ist gerade nicht erreichbar. Nach dem Auftrag erneut laden." }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        failure = "Die Webansicht wurde beendet. Bitte erneut laden."
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor ([URL]?) -> Void) { completionHandler(nil) }
    func webView(_ webView: WKWebView, decideMediaCapturePermissionsFor origin: WKSecurityOrigin, initiatedBy frame: WKFrameInfo, type: WKMediaCaptureType) async -> WKPermissionDecision { .deny }
}

struct WebContainer: NSViewRepresentable {
    let webView: WKWebView
    func makeNSView(context: Context) -> WKWebView { webView }
    func updateNSView(_ nsView: WKWebView, context: Context) {}
}

struct SurfaceView: View {
    @ObservedObject var surface: WebSurface
    var body: some View {
        ZStack {
            if let webView = surface.webView { WebContainer(webView: webView) }
            else { ProgressView("Oberfläche wird vorbereitet …") }
            if let failure = surface.failure {
                VStack(spacing: 14) {
                    Image(systemName: "network.slash").font(.title)
                    Text(failure).multilineTextAlignment(.center).frame(maxWidth: 420)
                    Button("Erneut laden") { surface.reload() }
                }.padding(28).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
            }
        }
    }
}
