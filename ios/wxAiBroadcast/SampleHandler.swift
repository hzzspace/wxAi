import ReplayKit
import CoreImage
import CoreGraphics
import CoreMedia
import CoreVideo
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
    private var cfgCodec = "h264"
    private var cfgBitrate = 0
    private var sendingFrame = false
    private let sendLock = NSLock()
    private var h264: H264Encoder?
    private var h264Key = ""
    private var pool: CVPixelBufferPool?
    private var poolW = 0
    private var poolH = 0
    // 帧回执流控：PC 收到一帧才发下一帧，杜绝 TCP 缓冲区里排队几秒
    private let ackLock = NSLock()
    private var _awaitingAckAt: CFTimeInterval = 0
    private var awaitingAckAt: CFTimeInterval {
        get {
            ackLock.lock()
            defer { ackLock.unlock() }
            return _awaitingAckAt
        }
        set {
            ackLock.lock()
            _awaitingAckAt = newValue
            ackLock.unlock()
        }
    }
    private var framesTotal = 0
    private var framesSinceFps = 0
    private var fpsWindowAt: CFTimeInterval = 0
    private var lastStatusAt: CFTimeInterval = 0
    private var encoderResetPending = false
    private var helloSent = false

    override func broadcastStarted(withSetupInfo setupInfo: [String: NSObject]?) {
        SharedConfig.registerDefaults()
        SharedConfig.setStatus("ws", false)
        SharedConfig.setStatus("active", true)
        SharedConfig.setStatus("startedAt", Date().timeIntervalSince1970)
        SharedConfig.setStatus("frames", 0)
        SharedConfig.setStatus("fps", 0)
        SharedConfig.setStatus("jpegKB", 0)
        SharedConfig.setStatus("codec", cfgCodec)
        SharedConfig.setStatus("lastError", "")
        resetEncoder()
        awaitingAckAt = 0
        framesTotal = 0
        framesSinceFps = 0
        fpsWindowAt = CACurrentMediaTime()
        lastStatusAt = 0
        helloSent = false

        guard let url = SharedConfig.frameURL else {
            SharedConfig.setStatus("lastError", "服务器地址无效：\(SharedConfig.host):\(SharedConfig.port)")
            return
        }
        let client = WSClient(url: url)
        client.onState = { [weak self] ok in
            SharedConfig.setStatus("ws", ok)
            if !ok { self?.awaitingAckAt = 0 }
        }
        client.onError = { message in
            SharedConfig.setStatus("lastError", message)
        }
        client.onText = { [weak self] text in
            self?.applyConfig(text)
        }
        SharedConfig.setStatus("version", Self.appVersion)
        ws = client
        client.connect()
    }

    private static var appVersion: String {
        let v = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
        let b = Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "?"
        return "\(v) (\(b))"
    }

    /// 控制台通过 WebSocket 下发画面参数：保存即生效，不依赖 App Group。
    private func applyConfig(_ text: String) {
        guard let data = text.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        // 帧回执：只负责把「等回执」状态清掉
        if (obj["type"] as? String) == "frame-ack" {
            awaitingAckAt = 0
            return
        }
        guard (obj["type"] as? String) == "config" else { return }
        if !helloSent {
            helloSent = true
            ws?.send(text: "{\"type\":\"hello\",\"h264\":true,\"version\":\"\(Self.appVersion)\"}")
        }
        if let v = obj["fps"] as? Int { cfgFps = max(1, min(v, 60)) }
        if let v = obj["maxWidth"] as? Int { cfgWidth = max(320, min(v, 720)) }
        if let v = obj["jpegQuality"] as? Double { cfgQuality = min(0.9, max(0.2, v)) }
        if let v = obj["bitrate"] as? Int, v > 0 { cfgBitrate = min(12_000_000, max(800_000, v)) }
        if let v = obj["codec"] as? String {
            let next = v.lowercased() == "jpeg" ? "jpeg" : "h264"
            if next != cfgCodec {
                cfgCodec = next
                encoderResetPending = true  // 真正 reset 放到视频线程，避免和编码并发
            }
        }
        SharedConfig.setStatus("cfgFps", cfgFps)
        SharedConfig.setStatus("cfgWidth", cfgWidth)
        SharedConfig.setStatus("cfgCodec", cfgCodec)
        SharedConfig.setStatus("codec", cfgCodec)
    }

    override func processSampleBuffer(_ sampleBuffer: CMSampleBuffer, with sampleBufferType: RPSampleBufferType) {
        guard sampleBufferType == .video else { return }

        let now = CACurrentMediaTime()
        if encoderResetPending {
            encoderResetPending = false
            resetEncoder()
        }
        // 等 PC 回执：最多 1 帧在途，延迟被 RTT 封顶；1.5s 无回执视为链路抖动，允许重发
        if awaitingAckAt > 0 {
            if now - awaitingAckAt < 1.5 { return }
            awaitingAckAt = 0
            let timeouts = (SharedConfig.statusDouble("ackTimeouts") ?? 0) + 1
            SharedConfig.setStatus("ackTimeouts", Int(timeouts))
        }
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

            // H.264 硬编码优先；初始化失败自动退回 JPEG。
            if cfgCodec == "h264", let encoder = ensureEncoder(w: outW, h: outH),
               let pb = makePixelBuffer(w: outW, h: outH) {
                let renderStart = CACurrentMediaTime()
                ciContext.render(
                    image,
                    to: pb,
                    bounds: CGRect(x: 0, y: 0, width: outW, height: outH),
                    colorSpace: CGColorSpaceCreateDeviceRGB()
                )
                encoder.encode(
                    pixelBuffer: pb,
                    presentationTime: CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
                )
                SharedConfig.setStatus("encodeMs", Int((CACurrentMediaTime() - renderStart) * 1000))
                return
            }

            let quality = min(cfgQuality, highFps ? 0.45 : 0.52)
            let key = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
            let encodeStart = CACurrentMediaTime()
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

            guard let client = ws else { return }
            sendLock.lock()
            if sendingFrame {
                sendLock.unlock()
                return
            }
            sendingFrame = true
            sendLock.unlock()
            client.send(data: packet) { [weak self] in
                guard let self else { return }
                self.sendLock.lock()
                self.sendingFrame = false
                self.sendLock.unlock()
            }
            noteFrameSent(w: outW, h: outH, bytes: jpeg.count, codec: "jpeg",
                          encodeMs: Int((CACurrentMediaTime() - encodeStart) * 1000))
        }
    }

    // MARK: - 状态上报（限频，UserDefaults 跨进程写很贵）

    private func noteFrameSent(w: Int, h: Int, bytes: Int, codec: String, encodeMs: Int) {
        let now = CACurrentMediaTime()
        awaitingAckAt = now
        framesTotal += 1
        framesSinceFps += 1

        let elapsed = now - fpsWindowAt
        if elapsed >= 1.0 {
            let fps = Double(framesSinceFps) / max(0.001, elapsed)
            SharedConfig.setStatus("fps", Int(fps.rounded()))
            framesSinceFps = 0
            fpsWindowAt = now
        }
        if now - lastStatusAt < 0.5 { return }
        lastStatusAt = now
        SharedConfig.setStatus("frameAt", Date().timeIntervalSince1970)
        SharedConfig.setStatus("width", w)
        SharedConfig.setStatus("height", h)
        SharedConfig.setStatus("seq", seq)
        SharedConfig.setStatus("jpegKB", bytes / 1024)
        SharedConfig.setStatus("frames", framesTotal)
        SharedConfig.setStatus("codec", codec)
        SharedConfig.setStatus("encodeMs", encodeMs)
    }

    // MARK: - H.264

    private func resetEncoder() {
        h264?.invalidate()
        h264 = nil
        h264Key = ""
        pool = nil
        poolW = 0
        poolH = 0
    }

    private func ensureEncoder(w: Int, h: Int) -> H264Encoder? {
        let fps = max(1, cfgFps)
        let autoBitrate = Int(Double(w * h) * 0.14 * Double(fps))
        let bitrate = min(8_000_000, max(1_000_000, cfgBitrate > 0 ? cfgBitrate : autoBitrate))
        let key = "\(w)x\(h)@\(fps)#\(bitrate)"
        if let enc = h264, h264Key == key { return enc }
        resetEncoder()
        guard let enc = H264Encoder(width: w, height: h, fps: fps, bitrate: bitrate) else {
            cfgCodec = "jpeg"
            SharedConfig.setStatus("codec", "jpeg")
            ws?.send(text: "{\"type\":\"hello\",\"h264\":false,\"version\":\"\(Self.appVersion)\"}")
            return nil
        }
        enc.onConfig = { [weak self] avcc, codec in
            self?.sendVideoConfig(avcc, codec: codec, w: w, h: h)
        }
        enc.onPacket = { [weak self] data, isKey, ts in
            self?.sendVideoPacket(data, isKey: isKey, ts: ts, w: w, h: h)
        }
        h264 = enc
        h264Key = key
        return enc
    }

    private func makePixelBuffer(w: Int, h: Int) -> CVPixelBuffer? {
        if pool == nil || poolW != w || poolH != h {
            let attrs: [String: Any] = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
                kCVPixelBufferWidthKey as String: w,
                kCVPixelBufferHeightKey as String: h,
                kCVPixelBufferIOSurfacePropertiesKey as String: [String: Any](),
            ]
            var p: CVPixelBufferPool?
            CVPixelBufferPoolCreate(kCFAllocatorDefault, nil, attrs as CFDictionary, &p)
            pool = p
            poolW = w
            poolH = h
        }
        guard let pool else { return nil }
        var pb: CVPixelBuffer?
        CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, pool, &pb)
        return pb
    }

    private func sendVideoConfig(_ avcc: Data, codec: String, w: Int, h: Int) {
        guard let client = ws else { return }
        let payload: [String: Any] = [
            "type": "video-config",
            "codec": codec,
            "description": avcc.base64EncodedString(),
            "width": w,
            "height": h,
        ]
        if let d = try? JSONSerialization.data(withJSONObject: payload),
           let s = String(data: d, encoding: .utf8) {
            client.send(text: s)
        }
        SharedConfig.setStatus("videoCodec", codec)
    }

    private func sendVideoPacket(_ data: Data, isKey: Bool, ts: Int64, w: Int, h: Int) {
        guard let client = ws else { return }
        sendLock.lock()
        if sendingFrame && !isKey {
            sendLock.unlock()
            return
        }
        sendingFrame = true
        sendLock.unlock()

        seq += 1
        var packet = Data(capacity: 28 + data.count)
        packet.append(contentsOf: Array("WXH1".utf8))
        func put32(_ v: UInt32) {
            var x = v.littleEndian
            withUnsafeBytes(of: &x) { packet.append(contentsOf: $0) }
        }
        func put64(_ v: UInt64) {
            var x = v.littleEndian
            withUnsafeBytes(of: &x) { packet.append(contentsOf: $0) }
        }
        put32(UInt32(seq))
        put64(UInt64(ts))
        put32(UInt32(w))
        put32(UInt32(h))
        put32(isKey ? 1 : 0)
        packet.append(data)

        client.send(data: packet) { [weak self] in
            guard let self else { return }
            self.sendLock.lock()
            self.sendingFrame = false
            self.sendLock.unlock()
        }
        noteFrameSent(w: w, h: h, bytes: data.count, codec: "h264", encodeMs: 0)
    }

    override func broadcastFinished() {
        resetEncoder()
        ws?.disconnect()
        awaitingAckAt = 0
        SharedConfig.setStatus("active", false)
        SharedConfig.setStatus("ws", false)
        SharedConfig.setStatus("fps", 0)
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