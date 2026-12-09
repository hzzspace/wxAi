import ReplayKit
import CoreImage
import CoreGraphics
import UIKit
import ImageIO

/// 只做“发帧”：ReplayKit 屏幕帧 -> 裁剪 -> 缩放 -> JPEG -> WebSocket。
/// 不调用 AVAssetWriter、不写 Photos、不写 Documents。
///
/// 稳定性优先：
/// - 活动时最高 8fps，空闲时 1~2.5fps 但仍持续保活（控制台不再长时间无帧）。
/// - 直接 CIContext 出 JPEG，避免 CGImage+UIImage 双份内存（ReplayKit 扩展内存很紧）。
/// - 输出宽度上限 640、质量上限 0.55，防止扩展被系统因内存回收。
final class SampleHandler: RPBroadcastSampleHandler {
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private var ws: WSClient?
    private var seq = 0
    private var lastSentAt: CFTimeInterval = 0
    private var cfgFps = SharedConfig.fps
    private var cfgWidth = SharedConfig.maxWidth
    private var cfgQuality = SharedConfig.jpegQuality
    private var sendingFrame = false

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
        client.onText = { [weak self] text in
            self?.applyConfig(text)
        }
        ws = client
        client.connect()
    }

    /// 控制台通过 WebSocket 下发画面参数：保存即生效，不依赖 App Group。
    private func applyConfig(_ text: String) {
        guard let data = text.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              (obj["type"] as? String) == "config" else { return }
        if let v = obj["fps"] as? Int { cfgFps = max(1, min(v, 60)) }
        if let v = obj["maxWidth"] as? Int { cfgWidth = max(320, min(v, 720)) }
        if let v = obj["jpegQuality"] as? Double { cfgQuality = min(0.9, max(0.2, v)) }
        SharedConfig.setStatus("cfgFps", cfgFps)
        SharedConfig.setStatus("cfgWidth", cfgWidth)
    }

    override func processSampleBuffer(_ sampleBuffer: CMSampleBuffer, with sampleBufferType: RPSampleBufferType) {
        guard sampleBufferType == .video else { return }

        let now = CACurrentMediaTime()
        // 固定帧率，不做空闲降频：流畅优先；参数可由控制台热下发。
        let maxFps = Double(min(cfgFps, 60))
        guard now - lastSentAt >= 1.0 / maxFps else { return }
        lastSentAt = now

        autoreleasepool {
            guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
            let exif = Self.exifOrientation(sampleBuffer)
            let full = CIImage(cvPixelBuffer: pixelBuffer).oriented(forExifOrientation: exif)
            let extent = full.extent
            guard extent.width > 1, extent.height > 1 else { return }

            let crop = SharedConfig.cropRect
            let cw = max(1, min(extent.width, crop.size.width * extent.width))
            let ch = max(1, min(extent.height, crop.size.height * extent.height))
            let cx = extent.minX + max(0, min(extent.width - cw, crop.origin.x * extent.width))
            let cy = extent.minY + max(0, min(extent.height - ch, crop.origin.y * extent.height))
            let rect = CGRect(x: cx, y: cy, width: cw, height: ch)
            var image = full
                .cropped(to: rect)
                .transformed(by: CGAffineTransform(translationX: -rect.minX, y: -rect.minY))

            let highFps = cfgFps >= 50
            let maxW = CGFloat(min(cfgWidth, highFps ? 480 : 600))
            if image.extent.width > maxW {
                let scale = maxW / image.extent.width
                image = image.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
            }
            let outW = Int(image.extent.width.rounded())
            let outH = Int(image.extent.height.rounded())

            let quality = min(cfgQuality, highFps ? 0.45 : 0.52)
            let key = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
            guard let jpeg = ciContext.jpegRepresentation(
                of: image,
                colorSpace: CGColorSpaceCreateDeviceRGB(),
                options: [key: quality]
            ) else { return }

            seq += 1
            // 二进制帧：magic + seq(u32) + ts(u64) + w(u32) + h(u32) + JPEG
            var packet = Data(capacity: jpeg.count + 24)
            packet.append(contentsOf: Array("WXF1".utf8))
            func put32(_ v: UInt32) {
                var x = v.littleEndian
                withUnsafeBytes(of: &x) { packet.append(contentsOf: $0) }
            }
            func put64(_ v: UInt64) {
                var x = v.littleEndian
                withUnsafeBytes(of: &x) { packet.append(contentsOf: $0) }
            }
            put32(UInt32(seq))
            put64(UInt64(Date().timeIntervalSince1970 * 1000))
            put32(UInt32(outW))
            put32(UInt32(outH))
            packet.append(jpeg)

            guard !sendingFrame, let client = ws else { return }
            sendingFrame = true
            client.send(data: packet) { [weak self] in
                self?.sendingFrame = false
            }
            SharedConfig.setStatus("frameAt", Date().timeIntervalSince1970)
            SharedConfig.setStatus("width", outW)
            SharedConfig.setStatus("height", outH)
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

    private static func signature(_ context: CIContext, _ image: CIImage) -> [UInt8] {
        let width = 32
        let height = 64
        let ext = image.extent
        guard ext.width > 0, ext.height > 0 else { return [] }
        let small = image.transformed(
            by: CGAffineTransform(scaleX: CGFloat(width) / ext.width, y: CGFloat(height) / ext.height)
        )
        guard let cg = context.createCGImage(small, from: CGRect(x: 0, y: 0, width: width, height: height)) else {
            return []
        }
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
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))
        }
        return data
    }

    private static func changed(_ current: [UInt8], _ previous: [UInt8]?) -> Bool {
        guard let previous, previous.count == current.count, !current.isEmpty else { return true }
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