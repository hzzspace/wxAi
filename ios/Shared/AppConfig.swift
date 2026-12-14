import Foundation
import CoreGraphics

/// App / Broadcast Extension / Keyboard Extension 共享配置。
/// 全部走 App Group，不写文件；只存 UserDefaults。
enum SharedConfig {
    static let appGroup = "group.com.wxai.bridge"

    static let defaultHost = "192.168.1.2"
    static let defaultPort = 8000
    static let defaultToken = "wxai-local"
    static let framePath = "/ws/ios/frame"
    static let keyboardPath = "/ws/ios/keyboard"

    /// 只在真正拿到 App Group 容器时才用共享 UserDefaults。
    /// 免费 Apple ID 常常没有 App Group 权限；此时退回 .standard，
    /// 扩展仍会使用下面 registerDefaults 里的默认值（PC IP/端口/token 正确即可用）。
    private static let groupDefaults: UserDefaults? = {
        guard FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroup) != nil else {
            return nil
        }
        return UserDefaults(suiteName: appGroup)
    }()

    static var appGroupAvailable: Bool { groupDefaults != nil }

    static var defaults: UserDefaults {
        groupDefaults ?? .standard
    }

    static func registerDefaults() {
        defaults.register(defaults: [
            "host": defaultHost,
            "port": defaultPort,
            "token": defaultToken,
            "deviceName": "iphone12",
            "fps": 30,
            "maxWidth": 600,
            "jpegQuality": 0.52,
            "cropX": 0.0,
            "cropY": 0.0,
            "cropW": 1.0,
            "cropH": 1.0,
        ])
    }

    static var host: String { defaults.string(forKey: "host") ?? defaultHost }
    static var port: Int { defaults.object(forKey: "port") as? Int ?? defaultPort }
    static var token: String { defaults.string(forKey: "token") ?? defaultToken }
    static var deviceName: String { defaults.string(forKey: "deviceName") ?? "iphone12" }
    static var fps: Int { max(1, defaults.object(forKey: "fps") as? Int ?? 30) }
    static var maxWidth: Int { max(320, defaults.object(forKey: "maxWidth") as? Int ?? 600) }
    static var jpegQuality: Double {
        let q = defaults.object(forKey: "jpegQuality") as? Double ?? 0.52
        return min(0.95, max(0.2, q))
    }

    static var cropRect: CGRect {
        let x = defaults.object(forKey: "cropX") as? Double ?? 0.0
        let y = defaults.object(forKey: "cropY") as? Double ?? 0.0
        let w = defaults.object(forKey: "cropW") as? Double ?? 1.0
        let h = defaults.object(forKey: "cropH") as? Double ?? 1.0
        return CGRect(x: x, y: y, width: max(0.05, w), height: max(0.05, h))
    }

    static var frameURL: URL? {
        var comps = URLComponents()
        comps.scheme = "ws"
        comps.host = host
        comps.port = port
        comps.path = framePath
        comps.queryItems = [
            URLQueryItem(name: "token", value: token),
            URLQueryItem(name: "device", value: deviceName),
        ]
        return comps.url
    }

    static var keyboardURL: URL? {
        var comps = URLComponents()
        comps.scheme = "ws"
        comps.host = host
        comps.port = port
        comps.path = keyboardPath
        comps.queryItems = [
            URLQueryItem(name: "token", value: token),
            URLQueryItem(name: "device", value: deviceName),
        ]
        return comps.url
    }

    static var statusURL: URL? {
        var comps = URLComponents()
        comps.scheme = "http"
        comps.host = host
        comps.port = port
        comps.path = "/api/v1/ios/status"
        return comps.url
    }

    // 状态写回，主 App 读取
    static func setStatus(_ key: String, _ value: Any) {
        defaults.set(value, forKey: "status.\(key)")
        defaults.set(Date().timeIntervalSince1970, forKey: "status.updatedAt")
    }

    static func status(_ key: String) -> Any? {
        defaults.object(forKey: "status.\(key)")
    }

    /// 跨进程读 App Group 前强制刷新一次，避免主 App 看到旧的缓存值。
    static func reloadStatus() {
        defaults.synchronize()
    }

    static func statusBool(_ key: String) -> Bool? {
        (defaults.object(forKey: "status.\(key)") as? NSNumber)?.boolValue
    }

    static func statusInt(_ key: String) -> Int? {
        (defaults.object(forKey: "status.\(key)") as? NSNumber)?.intValue
    }

    static func statusDouble(_ key: String) -> Double? {
        (defaults.object(forKey: "status.\(key)") as? NSNumber)?.doubleValue
    }

    static func statusText(_ key: String) -> String? {
        defaults.string(forKey: "status.\(key)")
    }

    /// 某个状态时间戳距今多少秒
    static func statusAge(_ key: String) -> Double? {
        guard let t = statusDouble(key), t > 0 else { return nil }
        return Date().timeIntervalSince1970 - t
    }
}
