import AppKit

@main
struct RenderIcon {
    @MainActor static func main() throws {
        let args = CommandLine.arguments
        guard args.count == 2 || args.count == 3 else { throw CocoaError(.fileReadInvalidFileName) }
        let size = NSSize(width: 1024, height: 1024)
        guard let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024,
                bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0),
              let context = NSGraphicsContext(bitmapImageRep: bitmap) else { throw CocoaError(.fileWriteUnknown) }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = context
        defer { NSGraphicsContext.restoreGraphicsState() }
        if args.count == 3 {
            guard let input = NSImage(contentsOfFile: args[2]), input.size.width == input.size.height,
                  let raster = input.representations.first,
                  raster.pixelsWide >= 1024, raster.pixelsHigh >= 1024 else {
                throw NSError(domain: "LocalAgent", code: 1, userInfo: [NSLocalizedDescriptionKey: "Icon-PNG muss quadratisch und mindestens 1024 Pixel groß sein."])
            }
            input.draw(in: NSRect(origin: .zero, size: size))
        } else {
            let tile = NSBezierPath(roundedRect: NSRect(x: 48, y: 48, width: 928, height: 928), xRadius: 204, yRadius: 204)
            NSColor(calibratedRed: 0.055, green: 0.063, blue: 0.075, alpha: 1).setFill()
            tile.fill()
            NSColor(calibratedWhite: 0.23, alpha: 1).setStroke()
            tile.lineWidth = 3; tile.stroke()
            // Original vector artwork, not an SF Symbol used as a logo.
            let chevron = NSBezierPath()
            chevron.move(to: NSPoint(x: 280, y: 660)); chevron.line(to: NSPoint(x: 430, y: 520)); chevron.line(to: NSPoint(x: 280, y: 380))
            chevron.lineWidth = 62; chevron.lineCapStyle = .round; chevron.lineJoinStyle = .round
            NSColor(calibratedWhite: 0.94, alpha: 1).setStroke(); chevron.stroke()
            let cursor = NSBezierPath(); cursor.move(to: NSPoint(x: 510, y: 380)); cursor.line(to: NSPoint(x: 735, y: 380))
            cursor.lineWidth = 58; cursor.lineCapStyle = .round; cursor.stroke()
            NSColor(calibratedRed: 0.65, green: 0.43, blue: 0.96, alpha: 1).setFill()
            NSBezierPath(ovalIn: NSRect(x: 725, y: 720, width: 92, height: 92)).fill()
        }
        guard let data = bitmap.representation(using: .png, properties: [:]) else { throw CocoaError(.fileWriteUnknown) }
        try data.write(to: URL(fileURLWithPath: args[1]))
    }
}
