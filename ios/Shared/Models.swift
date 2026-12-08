import Foundation
import CoreGraphics

struct FrameMeta: Codable {
    let type: String
    let device: String
    let seq: Int
    let ts: Int
    let width: Int
    let height: Int
    let cropX: Double
    let cropY: Double
    let cropW: Double
    let cropH: Double
    let jpeg: String
    let note: String?

    init(device: String, seq: Int, ts: Int, width: Int, height: Int,
         crop: CGRect, jpeg: Data, note: String? = nil) {
        self.type = "frame"
        self.device = device
        self.seq = seq
        self.ts = ts
        self.width = width
        self.height = height
        self.cropX = Double(crop.origin.x)
        self.cropY = Double(crop.origin.y)
        self.cropW = Double(crop.size.width)
        self.cropH = Double(crop.size.height)
        self.jpeg = jpeg.base64EncodedString()
        self.note = note
    }
}

struct KeyboardCommand: Codable {
    let type: String
    let text: String?
}
