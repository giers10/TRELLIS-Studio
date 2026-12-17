// Extract four pixel rectangles from one atlas without any scaling or rotation.
import Foundation
import CoreGraphics
import ImageIO

func fail(_ reason: String) -> Never {
    FileHandle.standardError.write(Data((reason + "\n").utf8))
    exit(1)
}
let args = CommandLine.arguments
guard args.count == 6, let source = CGImageSourceCreateWithURL(URL(fileURLWithPath:args[1]) as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { fail("Cannot open the turnaround atlas.") }
let w = image.width / 2, h = image.height / 2
for i in 0..<4 {
    let area = CGRect(x:(i%2)*(image.width-w), y:(i/2)*(image.height-h), width:w, height:h)
    let url = URL(fileURLWithPath: args[i+2])
    guard let view = image.cropping(to:area),
          let writer = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil) else {
        fail("Could not read the camera rectangle.")
    }
    CGImageDestinationAddImage(writer, view, nil)
    if !CGImageDestinationFinalize(writer) { fail("Could not write camera image.") }
}
