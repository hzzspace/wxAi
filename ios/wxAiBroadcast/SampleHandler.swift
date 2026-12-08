import ReplayKit
import CoreImage
import CoreGraphics
import UIKit

/// 只做“发帧”：ReplayKit 屏幕帧 -> 裁剪 -> 缩放 -> JPEG -> WebSocket。
/// 不调用 AVAssetWriter、不写 Photos、不写 Documents。
final class SampleHandler: RPBroadcastSampleHandler {
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private var ws: WSClient?
    private var seq = 0
    private var lastSentAt: CFTimeInterval = 0
    private var lastFullAt: CFTimeInterval = 0
    private var lastSignature: [UInt8]?

    override func broadcastStarted(withSetupInfo setupInfo: [String: NSObject]?) {
        SharedConfig.registerDefaults()
        SharedConfig.setStatus("ws", false)
        SharedConfig.setStatus("startedAt", Date().timeIntervalSince1970)

        guard let url = SharedConfig.frameURL else { return }
        let client = WSClient(url: url)
        client.onState = { ok in
            SharedConfig.setStatus("ws", ok)
        }
        client.onError = { message in
            SharedConfig.setStatus("lastError", message)
        }
        ws = client
        client.connect()
    }

    override func processSampleBuffer(_ sampleBuffer: CMSampleBuffer, with sampleBufferType: RPSampleBufferType) {
        guard sampleBufferType == .video else { return }

        let now = CACurrentMediaTime()
        let minInterval = 1.0 / Double(max(1, SharedConfig.fps))
        guard now - lastSentAt >= minInterval else { return }
        lastSentAt = now

        autoreleasepool {
            guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
            let exif = Self.exifOrientation(sampleBuffer)
            let ci = CIImage(cvPixelBuffer: pixelBuffer).oriented(forExifOrientation: exif)
            guard let full = ciContext.createCGImage(ci, from: ci.extent) else { return }

            let crop = SharedConfig.cropRect
            let cropped = Self.crop(full, normalized: crop) ?? full
            let resized = Self.resize(cropped, maxWidth: SharedConfig.maxWidth)

            // 帧差：画面没变化就不发，最多每 5 秒补一帧
            let signature = Self.graySignature(resized)
            let changed = Self.changed(signature, lastSignature)
            if !changed && now - lastFullAt < 5.0 {
                return
            }
            if changed {
                lastSignature = signature
                lastFullAt = now
            } else {
                lastFullAt = now
            }

            guard let jpeg = UIImage(cgImage: resized).jpegData(compressionQuality: SharedConfig.jpegQuality) else {
                return
            }

            seq += 1
            let meta = FrameMeta(
                device: SharedConfig.deviceName,
                seq: seq,
                ts: Int(Date().timeIntervalSince1970 * 1000),
                width: resized.width,
                height: resized.height,
                crop: crop,
                jpeg: jpeg
            )
            guard let data = try? JSONEncoder().encode(meta),
                  let text = String(data: data, encoding: .utf8) else { return }

            ws?.send(text: text)
            SharedConfig.setStatus("frameAt", Date().timeIntervalSince1970)
            SharedConfig.setStatus("width", resized.width)
            SharedConfig.setStatus("height", resized.height)
            SharedConfig.setStatus("seq", seq)
            SharedConfig.setStatus("jpegKB", jpeg.count / 1024)
        }
    }

    override func broadcastFinished() {
        ws?.disconnect()
        SharedConfig.setStatus("ws", false)
        SharedConfig.setStatus("stoppedAt", Date().timeIntervalSince1970)
    }

    // MARK: - Helpers

    private static func exifOrientation(_ sampleBuffer: CMSampleBuffer) -> Int32 {
        if let number = CMGetAttachment(
            sampleBuffer,
            key: RPVideoSampleOrientationKey as CFString,
            attachmentModeOut: nil
        ) as? NSNumber {
            let raw = number.uint32Value
            if raw >= 1 && raw <= 8 {
                return Int32(raw)
            }
        }
        return 1
    }

    private static func crop(_ image: CGImage, normalized rect: CGRect) -> CGImage? {
        let w = CGFloat(image.width)
        let h = CGFloat(image.height)
        let x = max(0, min(w - 1, rect.origin.x * w))
        let y = max(0, min(h - 1, rect.origin.y * h))
        let cw = max(1, min(w - x, rect.size.width * w))
        let ch = max(1, min(h - y, rect.size.height * h))
        return image.cropping(to: CGRect(x: x, y: y, width: cw, height: ch))
    }

    private static func resize(_ image: CGImage, maxWidth: Int) -> CGImage {
        if image.width <= maxWidth { return image }
        let scale = CGFloat(maxWidth) / CGFloat(image.width)
        let width = maxWidth
        let height = max(1, Int(CGFloat(image.height) * scale))
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: nil,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return image }
        ctx.interpolationQuality = .medium
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return ctx.makeImage() ?? image
    }

    private static func graySignature(_ image: CGImage) -> [UInt8] {
        let width = 32
        let height = 64
        var data = [UInt8](repeating: 0, count: width * height)
        data.withUnsafeMutableBufferPointer { buffer in
            guard let base = buffer.baseAddress else { return }
            let space = CGColorSpaceCreateDeviceGray()
            guard let ctx = CGContext(
                data: UnsafeMutableRawPointer(base),
                width: width,
                height: height,
                bitsPerComponent: 8,
                bytesPerRow: width,
                space: space,
                bitmapInfo: 0
            ) else { return }
            ctx.interpolationQuality = .low
            ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        }
        return data
    }

    private static func changed(_ current: [UInt8], _ previous: [UInt8]?) -> Bool {
        guard let previous, previous.count == current.count else { return true }
        var total = 0
        for i in 0..<current.count {
            let a = Int(current[i])
            let b = Int(previous[i])
            total += abs(a - b)
        }
        let mean = Double(total) / Double(current.count)
        return mean > 2.0
    }
}
