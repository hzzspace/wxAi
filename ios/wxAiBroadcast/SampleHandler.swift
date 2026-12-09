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
    private var lastSigAt: CFTimeInterval = 0
    private var lastSig: [UInt8]?
    private var activeUntil: CFTimeInterval = 0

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
        // 固定帧率（低/中/高），不做空闲降频；默认高。
        let maxFps = Double(min(max(1, SharedConfig.fps), 30))
        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        let exif = Self.exifOrientation(sampleBuffer)
        let oriented = CIImage(cvPixelBuffer: pixelBuffer).oriented(forExifOrientation: exif)

        // 变化检测：画面在动就按最高帧率，静止就降到 5fps，省 CPU/带宽。
        if now - lastSigAt >= 1.0 / 15.0 {
            lastSigAt = now
            let sig = Self.signature(ciContext, oriented)
            if Self.changed(sig, lastSig) {
                lastSig = sig
                activeUntil = now + 1.5
            }
        }
        let targetFps = now < activeUntil ? maxFps : 5.0
        guard now - lastSentAt >= 1.0 / targetFps else { return }
        lastSentAt = now

        autoreleasepool {
            let full = oriented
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

            let maxW = CGFloat(min(SharedConfig.maxWidth, 720))
            if image.extent.width > maxW {
                let scale = maxW / image.extent.width
                image = image.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
            }
            let outW = Int(image.extent.width.rounded())
            let outH = Int(image.extent.height.rounded())

            let quality = min(SharedConfig.jpegQuality, 0.62)
            let key = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
            guard let jpeg = ciContext.jpegRepresentation(
                of: image,
                colorSpace: CGColorSpaceCreateDeviceRGB(),
                options: [key: quality]
            ) else { return }

            seq += 1
            let meta = FrameMeta(
                device: SharedConfig.deviceName,
                seq: seq,
                ts: Int(Date().timeIntervalSince1970 * 1000),
                width: outW,
                height: outH,
                crop: crop,
                jpeg: jpeg
            )
            guard let data = try? JSONEncoder().encode(meta),
                  let text = String(data: data, encoding: .utf8) else { return }

            ws?.send(text: text)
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