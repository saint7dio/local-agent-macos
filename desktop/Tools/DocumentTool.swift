import Foundation
import AppKit
import PDFKit
import Vision
import CoreText
import Darwin

struct SourceSection: Codable {
    let id: String
    let label: String
    let text: String
    let method: String
}
struct Extraction: Encodable {
    let version = 1
    let sections: [SourceSection]
    let warnings: [String]
}
enum DocumentFailure: Error { case invalid(String) }

@main
struct DocumentTool {
    static func main() {
        do {
            var cpu = rlimit(rlim_cur: 40, rlim_max: 45)
            var files = rlimit(rlim_cur: 64, rlim_max: 64)
            var children = rlimit(rlim_cur: 0, rlim_max: 0)
            var fileSize = rlimit(rlim_cur: 64 * 1024 * 1024, rlim_max: 64 * 1024 * 1024)
            guard setrlimit(RLIMIT_CPU, &cpu) == 0, setrlimit(RLIMIT_NOFILE, &files) == 0,
                  setrlimit(RLIMIT_NPROC, &children) == 0, setrlimit(RLIMIT_FSIZE, &fileSize) == 0 else { throw DocumentFailure.invalid("Ausführungsgrenzen nicht verfügbar.") }
            let args = CommandLine.arguments
            guard args.count >= 3 else { throw DocumentFailure.invalid("Ungültige Dokumentaktion.") }
            if args[1] == "extract" { try extract(URL(fileURLWithPath: args[2])) }
            else if args[1] == "pdf", args.count == 4 { try makePDF(URL(fileURLWithPath: args[2]), URL(fileURLWithPath: args[3])) }
            else if args[1] == "probe", args.count == 5 { try probe(URL(fileURLWithPath: args[2]), URL(fileURLWithPath: args[3]), URL(fileURLWithPath: args[4])) }
            else { throw DocumentFailure.invalid("Dokumentaktion nicht erlaubt.") }
        } catch {
            let message: String
            if case DocumentFailure.invalid(let text) = error { message = text }
            else { message = "PDF konnte nicht lokal verarbeitet werden." }
            let data = try! JSONSerialization.data(withJSONObject: ["error": message])
            FileHandle.standardOutput.write(data)
            exit(1)
        }
    }

    // Fixed diagnostic, never exposed as a socket method or selected by data.
    static func probe(_ source: URL, _ outside: URL, _ scratch: URL) throws {
        var checks: [String: Bool] = [:]
        checks["input_read"] = (try? Data(contentsOf: source)) != nil
        checks["outside_read_blocked"] = (try? Data(contentsOf: outside)) == nil
        let alternate = URL(fileURLWithPath: "/System/Volumes/Data" + outside.path)
        if FileManager.default.fileExists(atPath: alternate.path) { checks["alternate_read_blocked"] = (try? Data(contentsOf: alternate)) == nil }
        do { try Data("denied".utf8).write(to: source); checks["input_write_blocked"] = false }
        catch { checks["input_write_blocked"] = true }
        try Data("temporary".utf8).write(to: scratch.appendingPathComponent("probe.txt"))
        checks["scratch_write"] = true
        let process = Process(); process.executableURL = URL(fileURLWithPath: "/bin/sh"); process.arguments = ["-c", "exit 0"]
        do { try process.run(); process.waitUntilExit(); checks["shell_blocked"] = false }
        catch { checks["shell_blocked"] = true }
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        if fd >= 0 {
            var address = sockaddr_in(); address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size); address.sin_family = sa_family_t(AF_INET)
            address.sin_port = UInt16(11436).bigEndian; address.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
            let result = withUnsafePointer(to: &address) { pointer in pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
            checks["network_blocked"] = result == -1 && (errno == EPERM || errno == EACCES)
            close(fd)
        } else { checks["network_blocked"] = errno == EPERM || errno == EACCES }
        FileHandle.standardOutput.write(try JSONEncoder().encode(checks))
        if checks.values.contains(false) { exit(1) }
    }

    static func extract(_ source: URL) throws {
        guard let document = PDFDocument(url: source), !document.isLocked, document.pageCount > 0 else {
            throw DocumentFailure.invalid("PDF ist ungültig oder passwortgeschützt.")
        }
        guard document.pageCount <= 50 else { throw DocumentFailure.invalid("PDF hat mehr als 50 Seiten. Bitte einen Ausschnitt importieren.") }
        var sections: [SourceSection] = []
        var warnings: [String] = []
        var bytes = 0
        for index in 0..<document.pageCount {
            try autoreleasepool {
                guard let page = document.page(at: index) else { throw DocumentFailure.invalid("PDF-Seite nicht lesbar.") }
                var value = page.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                var method = "text"
                if value.isEmpty {
                    method = "ocr"
                    let image = page.thumbnail(of: NSSize(width: 1600, height: 2000), for: .mediaBox)
                    var rect = CGRect(origin: .zero, size: image.size)
                    if let cg = image.cgImage(forProposedRect: &rect, context: nil, hints: nil) {
                        let request = VNRecognizeTextRequest()
                        request.recognitionLevel = .accurate
                        request.recognitionLanguages = ["de-DE", "en-US"]
                        request.usesLanguageCorrection = false
                        do {
                            for (stage,devices) in try request.supportedComputeStageDevices {
                                if let cpu = devices.first(where: { if case .cpu = $0 { return true }; return false }) {
                                    request.setComputeDevice(cpu, for: stage)
                                }
                            }
                            try VNImageRequestHandler(cgImage: cg).perform([request])
                            let observations = request.results ?? []
                            value = observations.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
                            if observations.contains(where: { ($0.topCandidates(1).first?.confidence ?? 0) < 0.8 }) {
                                warnings.append("Seite \(index + 1): unsichere OCR-Erkennung. Zahlen und Namen am Original prüfen.")
                            }
                        } catch {
                            #if DEBUG
                            FileHandle.standardError.write(Data(("OCR: \(error)\n").utf8))
                            #endif
                            warnings.append("Seite \(index + 1): lokale Texterkennung nicht verfügbar.")
                        }
                    }
                    if !value.isEmpty { warnings.append("Seite \(index + 1): Text lokal aus einem Bild erkannt; Erkennungsfehler sind möglich.") }
                }
                if value.isEmpty { warnings.append("Seite \(index + 1): kein lesbarer Text erkannt."); value = "[Kein lesbarer Text erkannt]"; method = "unreadable" }
                bytes += value.utf8.count
                guard bytes <= 480 * 1024 else { throw DocumentFailure.invalid("PDF-Text zu groß. Bitte Dokument aufteilen.") }
                sections.append(SourceSection(id: "s\(index + 1)", label: "Seite \(index + 1)", text: value, method: method))
            }
        }
        guard sections.contains(where: { $0.method != "unreadable" }) else { throw DocumentFailure.invalid("PDF enthält keinen lesbaren Text; die lokale OCR konnte nichts zuverlässig auslesen.") }
        warnings.append("PDF-Textreihenfolge kann vom Layout abweichen. Bilder, Formulare, Kommentare und Links werden nicht ausgeführt oder als vollständiger Dokumentinhalt interpretiert.")
        let result = Extraction(sections: sections, warnings: warnings)
        FileHandle.standardOutput.write(try JSONEncoder().encode(result))
    }

    static func makePDF(_ input: URL, _ output: URL) throws {
        let raw = try Data(contentsOf: input)
        guard raw.count <= 100_000,
              let object = try JSONSerialization.jsonObject(with: raw) as? [String: String],
              let title = object["title"], let content = object["content"] else { throw DocumentFailure.invalid("PDF-Entwurf ungültig.") }
        let text = NSMutableAttributedString(string: title + "\n\n", attributes: [
            .font: NSFont.boldSystemFont(ofSize: 18), .foregroundColor: NSColor.black])
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = 3
        paragraph.paragraphSpacing = 6
        text.append(NSAttributedString(string: content, attributes: [
            .font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.black, .paragraphStyle: paragraph]))
        let framesetter = CTFramesetterCreateWithAttributedString(text as CFAttributedString)
        let data = NSMutableData()
        guard let consumer = CGDataConsumer(data: data as CFMutableData) else { throw DocumentFailure.invalid("PDF-Ausgabe nicht verfügbar.") }
        var page = CGRect(x: 0, y: 0, width: 595.28, height: 841.89)
        guard let context = CGContext(consumer: consumer, mediaBox: &page, nil) else { throw DocumentFailure.invalid("PDF konnte nicht angelegt werden.") }
        var offset = 0
        var count = 0
        while offset < text.length {
            count += 1
            guard count <= 50 else { throw DocumentFailure.invalid("PDF benötigt mehr als 50 Seiten.") }
            context.beginPDFPage(nil)
            let box = CGPath(rect: CGRect(x: 48, y: 52, width: page.width - 96, height: page.height - 100), transform: nil)
            let frame = CTFramesetterCreateFrame(framesetter, CFRange(location: offset, length: 0), box, nil)
            CTFrameDraw(frame, context)
            let used = CTFrameGetVisibleStringRange(frame)
            guard used.length > 0 else { throw DocumentFailure.invalid("PDF-Text konnte nicht umbrochen werden.") }
            offset += used.length
            let footer = NSAttributedString(string: "\(count)", attributes: [.font: NSFont.systemFont(ofSize: 9), .foregroundColor: NSColor.darkGray])
            context.textPosition = CGPoint(x: 48, y: 28)
            CTLineDraw(CTLineCreateWithAttributedString(footer), context)
            context.endPDFPage()
        }
        context.closePDF()
        try (data as Data).write(to: output)
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: ["version": 1, "pages": count]))
    }
}
