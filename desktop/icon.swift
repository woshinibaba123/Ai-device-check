import AppKit

let output = URL(fileURLWithPath: CommandLine.arguments[1])
let image = NSImage(size: NSSize(width: 1024, height: 1024), flipped: false) { _ in
    let tile = NSBezierPath(roundedRect: NSRect(x: 68, y: 68, width: 888, height: 888), xRadius: 204, yRadius: 204)
    let navy = NSColor(srgbRed: 0.05, green: 0.14, blue: 0.29, alpha: 1)
    let blue = NSColor(srgbRed: 0.14, green: 0.37, blue: 0.82, alpha: 1)
    NSGradient(starting: navy, ending: blue)?.draw(in: tile, angle: 52)
    let phone = NSBezierPath(roundedRect: NSRect(x: 306, y: 231, width: 366, height: 570), xRadius: 78, yRadius: 78)
    NSColor(srgbRed: 0.08, green: 0.19, blue: 0.39, alpha: 1).setFill()
    phone.fill()
    NSColor.white.setStroke()
    phone.lineWidth = 26
    phone.stroke()
    NSColor.white.withAlphaComponent(0.75).setFill()
    NSBezierPath(roundedRect: NSRect(x: 441, y: 743, width: 96, height: 17), xRadius: 8, yRadius: 8).fill()
    NSBezierPath(roundedRect: NSRect(x: 440, y: 279, width: 98, height: 12), xRadius: 6, yRadius: 6).fill()
    let badge = NSBezierPath(ovalIn: NSRect(x: 526, y: 366, width: 258, height: 258))
    NSGradient(starting: NSColor(srgbRed: 0.30, green: 0.92, blue: 0.80, alpha: 1),
               ending: NSColor(srgbRed: 0.57, green: 0.98, blue: 0.84, alpha: 1))?.draw(in: badge, angle: 65)
    let check = NSBezierPath()
    check.move(to: NSPoint(x: 596, y: 489))
    check.line(to: NSPoint(x: 639, y: 446))
    check.line(to: NSPoint(x: 715, y: 535))
    check.lineWidth = 24
    check.lineCapStyle = .round
    check.lineJoinStyle = .round
    navy.setStroke()
    check.stroke()
    return true
}

for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = size * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        image.draw(in: NSRect(x: 0, y: 0, width: pixels, height: pixels))
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 2 ? "@2x" : ""
        try bitmap.representation(using: .png, properties: [:])!
            .write(to: output.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
    }
}
