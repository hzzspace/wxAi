import Foundation
import CoreMedia
import CoreVideo
import QuartzCore
import VideoToolbox

/// H.264 硬编码（VideoToolbox）。输出 AVCC（4 字节长度前缀的 NAL），
/// 并在格式变化时回调 SPS/PPS（avcC），供浏览器 WebCodecs 配置解码器。
final class H264Encoder {
    private let width: Int
    private let height: Int
    private var session: VTCompressionSession?
    private var lastFormat: CMFormatDescription?
    private var started = false
    private let lock = NSLock()
    private var inFlight = false

    /// (avcC, codec string)
    var onConfig: ((Data, String) -> Void)?
    /// (AVCC data, isKeyframe, ptsMilliseconds)
    var onPacket: ((Data, Bool, Int64) -> Void)?

    init?(width: Int, height: Int, fps: Int, bitrate: Int) {
        self.width = max(2, width)
        self.height = max(2, height)

        var s: VTCompressionSession?
        let status = VTCompressionSessionCreate(
            allocator: kCFAllocatorDefault,
            width: Int32(self.width),
            height: Int32(self.height),
            codecType: kCMVideoCodecType_H264,
            encoderSpecification: nil,
            imageBufferAttributes: nil,
            compressedDataAllocator: nil,
            outputCallback: nil,
            refcon: nil,
            compressionSessionOut: &s
        )
        guard status == noErr, let session = s else { return nil }
        self.session = session

        let properties: [CFString: Any] = [
            kVTCompressionPropertyKey_RealTime: true,
            kVTCompressionPropertyKey_ProfileLevel: kVTProfileLevel_H264_Baseline_AutoLevel,
            kVTCompressionPropertyKey_AllowFrameReordering: false,
            kVTCompressionPropertyKey_MaxKeyFrameInterval: max(1, fps * 2),
            kVTCompressionPropertyKey_ExpectedFrameRate: fps,
            kVTCompressionPropertyKey_AverageBitRate: bitrate,
        ]
        VTSessionSetProperties(session, propertyDictionary: properties as CFDictionary)
        VTCompressionSessionPrepareToEncodeFrames(session)
    }

    func encode(pixelBuffer: CVPixelBuffer, presentationTime: CMTime) {
        guard let session else { return }
        lock.lock()
        if inFlight {
            lock.unlock()
            return
        }
        inFlight = true
        lock.unlock()

        let pts = presentationTime.isValid ? presentationTime
            : CMTime(seconds: CACurrentMediaTime(), preferredTimescale: 600)
        VTCompressionSessionEncodeFrameWithOutputHandler(
            session,
            imageBuffer: pixelBuffer,
            presentationTimeStamp: pts,
            duration: .invalid,
            frameProperties: nil,
            sourceFrameRefcon: nil,
            infoFlagsOut: nil,
            outputHandler: { [weak self] status, _, sampleBuffer in
                guard let self else { return }
                self.lock.lock()
                self.inFlight = false
                self.lock.unlock()
                guard status == noErr, let sb = sampleBuffer else { return }
                self.handle(sb)
            }
        )
    }

    func invalidate() {
        if let session {
            VTCompressionSessionInvalidate(session)
        }
        session = nil
    }

    // MARK: - 输出

    private func handle(_ sampleBuffer: CMSampleBuffer) {
        guard let fmt = CMSampleBufferGetFormatDescription(sampleBuffer) else { return }
        if lastFormat == nil || !CMFormatDescriptionEqual(fmt, otherFormatDescription: lastFormat!) {
            lastFormat = fmt
            if let (avcc, codec) = Self.avcC(from: fmt) {
                onConfig?(avcc, codec)
            }
        }

        var isKey = true
        if let arr = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false)
            as? [[CFString: Any]],
           let first = arr.first,
           let notSync = first[kCMSampleAttachmentKey_NotSync] as? Bool {
            isKey = !notSync
        }

        guard let dataBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }
        var total = 0
        var ptr: UnsafeMutablePointer<Int8>?
        let st = CMBlockBufferGetDataPointer(
            dataBuffer, atOffset: 0, lengthAtOffsetOut: nil,
            totalLengthOut: &total, dataPointerOut: &ptr
        )
        guard st == noErr, let p = ptr, total > 0 else { return }
        let data = Data(bytes: UnsafeRawPointer(p), count: total)
        let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
        let ms = pts.isValid ? Int64(pts.seconds * 1000) : Int64(Date().timeIntervalSince1970 * 1000)
        onPacket?(data, isKey, ms)
    }

    private static func avcC(from fmt: CMFormatDescription) -> (Data, String)? {
        var spsPtr: UnsafePointer<UInt8>?
        var spsLen = 0
        var ppsPtr: UnsafePointer<UInt8>?
        var ppsLen = 0
        var count = 0
        var nalLen: Int32 = 4
        guard CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
            fmt, parameterSetIndex: 0,
            parameterSetPointerOut: &spsPtr, parameterSetSizeOut: &spsLen,
            parameterSetCountOut: &count, nalUnitHeaderLengthOut: &nalLen
        ) == noErr,
        CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
            fmt, parameterSetIndex: 1,
            parameterSetPointerOut: &ppsPtr, parameterSetSizeOut: &ppsLen,
            parameterSetCountOut: &count, nalUnitHeaderLengthOut: &nalLen
        ) == noErr,
        let sps = spsPtr, let pps = ppsPtr, spsLen > 3, ppsLen > 0 else {
            return nil
        }

        var d = Data([0x01, sps[1], sps[2], sps[3], 0xFF, 0xE1])
        d.append(UInt8((spsLen >> 8) & 0xFF))
        d.append(UInt8(spsLen & 0xFF))
        d.append(sps, count: spsLen)
        d.append(0x01)
        d.append(UInt8((ppsLen >> 8) & 0xFF))
        d.append(UInt8(ppsLen & 0xFF))
        d.append(pps, count: ppsLen)
        let codec = String(format: "avc1.%02X%02X%02X", sps[1], sps[2], sps[3])
        return (d, codec)
    }
}
