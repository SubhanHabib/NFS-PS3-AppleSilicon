import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

// Draw the same artwork within the standard inset of a macOS rounded app icon.
let input = URL(fileURLWithPath: CommandLine.arguments[1])
let output = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
guard let source = CGImageSourceCreateWithURL(input as CFURL, nil),
      let artwork = CGImageSourceCreateImageAtIndex(source, 0, nil),
      let rgb = CGColorSpace(name: CGColorSpace.sRGB) else { fatalError("Cannot load icon artwork") }

for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        guard let context = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: rgb, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { fatalError("Cannot create icon canvas") }
        let factor = CGFloat(pixels) / 1024
        context.scaleBy(x: factor, y: factor)
        let bounds = CGRect(x: 100, y: 100, width: 824, height: 824)
        context.addPath(CGPath(roundedRect: bounds, cornerWidth: 184, cornerHeight: 184, transform: nil))
        context.clip()
        context.interpolationQuality = .high
        context.draw(artwork, in: bounds)
        let suffix = scale == 2 ? "@2x" : ""
        let dest = output.appendingPathComponent("icon_\(points)x\(points)\(suffix).png")
        guard let image = context.makeImage(),
              let png = CGImageDestinationCreateWithURL(dest as CFURL, UTType.png.identifier as CFString, 1, nil)
        else { fatalError("Cannot create icon image") }
        CGImageDestinationAddImage(png, image, nil)
        guard CGImageDestinationFinalize(png) else { fatalError("Cannot write icon image") }
    }
}
