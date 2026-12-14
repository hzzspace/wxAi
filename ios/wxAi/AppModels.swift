import Foundation
import Combine
import SwiftUI
import UIKit

// MARK: - 数据模型

struct AppliedFrame: Decodable {
    var fps: Int?
    var maxWidth: Int?
    var jpegQuality: Double?
    var codec: String?
    var bitrate: Int?
}

struct AdaptiveInfo: Decodable {
    var level: Int?
    var transitMs: Int?
    var queueDelayMs: Int?
    var fps: Int?
    var maxWidth: Int?
    var jpegQuality: Double?
    var codec: String?
    var h264Unsupported: Bool?
}

struct QueueCounts: Decodable {
    var pending: Int?
    var running: Int?
    var done: Int?
    var failed: Int?
    var skipped: Int?
    var total: Int?
}

private struct QueueResponse: Decodable {
    var summary: QueueCounts?
}

struct IosStatus: Decodable {
    var frameConnected: Bool?
    var keyboardClients: Int?
    var device: String?
    var seq: Int?
    var width: Int?
    var height: Int?
    var age: Double?
    var latencyMs: Int?
    var queueDelayMs: Int?
    var jpegBytes: Int?
    var applied: AppliedFrame?
    var adaptive: AdaptiveInfo?
    var h264Unsupported: Bool?
    var src: String?
}

struct ServiceStatus: Decodable {
    var orchestrator: Bool?
    var kb: Bool?
    var stream: Bool?
    var console: Bool?
}

struct AgentStatus: Decodable {
    var online: Bool?
    var age: Double?
    var device: String?
    var dryRun: Bool?
}

struct ControlData: Decodable {
    var services: ServiceStatus?
    var agent: AgentStatus?
    var ios: IosStatus?
}

struct RectModel: Codable, Equatable {
    var x: Double
    var y: Double
    var w: Double
    var h: Double
}

struct IosProfile: Codable, Equatable {
    var title: RectModel = RectModel(x: 0.22, y: 0.035, w: 0.56, h: 0.07)
    var chat: RectModel = RectModel(x: 0.0, y: 0.10, w: 0.82, h: 0.70)
    var input: RectModel = RectModel(x: 0.0, y: 0.80, w: 1.0, h: 0.10)
    var selfThreshold: Double = 0.55
    var titleTtl: Double = 4.0
}

struct FeaturePoint: Codable, Equatable {
    var x: Double
    var y: Double
}

/// 微信各处特征坐标（归一化 0~1）。键盘弹出前后输入框位置不同，分开标。
struct IosFeatures: Codable, Equatable {
    // 消息列表页
    var listBack = FeaturePoint(x: 0.08, y: 0.07)
    var listItem = FeaturePoint(x: 0.35, y: 0.30)
    var listSearch = FeaturePoint(x: 0.5, y: 0.07)
    // 聊天页（键盘收起）
    var chatBack = FeaturePoint(x: 0.07, y: 0.07)
    var chatInput = FeaturePoint(x: 0.40, y: 0.93)
    var chatSend = FeaturePoint(x: 0.92, y: 0.93)
    // 聊天页（键盘弹出）
    var chatInputKb = FeaturePoint(x: 0.40, y: 0.70)
    var chatSendKb = FeaturePoint(x: 0.92, y: 0.70)
    // 列表 @ 角标
    var atBadge = FeaturePoint(x: 0.85, y: 0.30)
}

struct LogItem: Decodable, Identifiable {
    var id: String
    var ts: Int
    var level: String
    var node: String
    var msg: String

    var date: Date { Date(timeIntervalSince1970: Double(ts) / 1000) }
}

// MARK: - 信封

private struct Envelope<T: Decodable>: Decodable {
    var code: Int?
    var data: T?
}

// MARK: - 应用模型

/// 广播扩展写回 App Group 的真实状态（主 App 直接读，不再靠 PC 猜测）
struct ExtStatus: Equatable {
    var available = false
    var active = false
    var ws = false
    var frames = 0
    var fps = 0
    var width = 0
    var height = 0
    var jpegKB = 0
    var codec = "—"
    var encodeMs = 0
    var ackTimeouts = 0
    var lastError = ""
    var frameAge: Double?
    var updatedAge: Double?
}

struct FrameCfgBody: Encodable {
    var fps: Int
    var maxWidth: Int
    var jpegQuality: Double
    var codec: String
}

final class AppModel: ObservableObject {
    @Published var ios: IosStatus?
    @Published var control: ControlData?
    @Published var profile = IosProfile()
    @Published var features = IosFeatures()
    @Published var logs: [LogItem] = []
    @Published var lastError: String?
    @Published var toast: String?

    // 扩展真实状态 + PC 可达性
    @Published var ext = ExtStatus()
    @Published var pcReachable: Bool?
    @Published var pcRttMs: Int?
    @Published var pcError: String?
    @Published var queueCounts: QueueCounts?

    // 安装自检
    @Published var appGroupOK = SharedConfig.appGroupAvailable
    @Published var broadcastExt = false
    @Published var keyboardExt = false
    @Published var foundExts: [String] = []

    private var timer: Timer?
    private var ticks = 0

    var baseURL: URL? {
        let host = SharedConfig.host.trimmingCharacters(in: .whitespaces)
        return URL(string: "http://\(host):\(SharedConfig.port)")
    }

    /// PC 端确认有画面在流动（不依赖 App Group，免费账号也准）
    var live: Bool {
        guard let ios else { return false }
        return (ios.frameConnected ?? false) && (ios.age ?? 999) < 10
    }

    /// 综合判断：USB 直连画面优先；否则看扩展推流 / PC 收帧
    var streaming: Bool {
        if usbStreaming { return true }
        if ext.available && ext.active {
            return ext.ws && (ext.frameAge ?? 999) < 5
        }
        return live
    }

    var usbStreaming: Bool {
        (ios?.src == "usb") && (ios?.frameConnected ?? false) && (ios?.age ?? 999) < 3
    }

    var isUSB: Bool { ios?.src == "usb" }

    /// 排队延迟：相对「链路最佳状态」多出来的等待，0 = 实时；比原始 transit 更好懂
    var latencyMs: Int? { ios?.queueDelayMs ?? ios?.adaptive?.queueDelayMs }

    var qualityText: String {
        if isUSB, let w = ios?.width, let h = ios?.height, w > 0, h > 0 {
            return "\(w)×\(h)"
        }
        let w = ios?.applied?.maxWidth ?? ios?.width ?? 0
        let f = ios?.applied?.fps ?? 0
        guard w > 0 else { return "—" }
        return "\(w)p · \(f)fps"
    }

    var trafficText: String {
        if isUSB { return "USB 直连" }
        guard let kb = ios?.jpegBytes, kb > 0, let fps = ios?.applied?.fps, fps > 0 else { return "—" }
        let mbit = Double(kb) / 1024.0 * 8.0 * Double(fps)
        return String(format: "%.1f Mbps", mbit)
    }

    var frameURL: URL? {
        guard var c = URLComponents(url: baseURL ?? URL(string: "http://127.0.0.1")!, resolvingAgainstBaseURL: false)
        else { return nil }
        c.path = "/api/v1/ios/frame.jpg"
        c.queryItems = [URLQueryItem(name: "t", value: String(Int(Date().timeIntervalSince1970)))]
        return c.url
    }

    func start() {
        // USB 直连方案已废弃（无 SIM 无法开热点）；键盘仍走 WiFi，自动纠正旧地址
        if SharedConfig.host.hasPrefix("172.20.10.") {
            SharedConfig.defaults.set(SharedConfig.defaultHost, forKey: "host")
        }
        scanExtensions()
        refreshExt()
        refresh()
        ping()
        loadQueue()
        loadProfile()
        loadFeatures()
        loadLogs()
        UIApplication.shared.isIdleTimerDisabled = true
        timer?.invalidate()
        ticks = 0
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.ticks += 1
            self.refreshExt()
            if self.ticks % 2 == 0 { self.refresh() }
            if self.ticks % 4 == 0 { self.ping() }
            if self.ticks % 5 == 0 { self.loadLogs() }
            if self.ticks % 5 == 0 { self.loadQueue() }
        }
    }

    /// 读取广播扩展写回的真实状态（App Group）
    func refreshExt() {
        guard appGroupOK else {
            ext.available = false
            return
        }
        SharedConfig.reloadStatus()
        var s = ExtStatus()
        s.available = true
        s.active = SharedConfig.statusBool("active") ?? false
        s.ws = SharedConfig.statusBool("ws") ?? false
        s.frames = SharedConfig.statusInt("frames") ?? 0
        s.fps = SharedConfig.statusInt("fps") ?? 0
        s.width = SharedConfig.statusInt("width") ?? 0
        s.height = SharedConfig.statusInt("height") ?? 0
        s.jpegKB = SharedConfig.statusInt("jpegKB") ?? 0
        s.codec = SharedConfig.statusText("codec") ?? "—"
        s.encodeMs = SharedConfig.statusInt("encodeMs") ?? 0
        s.ackTimeouts = SharedConfig.statusInt("ackTimeouts") ?? 0
        s.lastError = SharedConfig.statusText("lastError") ?? ""
        s.frameAge = SharedConfig.statusAge("frameAt")
        s.updatedAge = SharedConfig.statusAge("updatedAt")
        if ext != s { ext = s }
    }

    /// 主动探测 PC 是否可达（画面没开也能判断连接）
    func ping() {
        guard let base = baseURL, let url = URL(string: "\(base.absoluteString)/api/v1/health") else { return }
        var req = URLRequest(url: url)
        req.timeoutInterval = 3
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let started = Date().timeIntervalSince1970
        URLSession.shared.dataTask(with: req) { [weak self] _, resp, err in
            let ms = Int((Date().timeIntervalSince1970 - started) * 1000)
            DispatchQueue.main.async {
                guard let self else { return }
                if err == nil, (resp as? HTTPURLResponse)?.statusCode == 200 {
                    self.pcReachable = true
                    self.pcRttMs = ms
                    self.pcError = nil
                } else {
                    self.pcReachable = false
                    self.pcError = err?.localizedDescription ?? "HTTP \((resp as? HTTPURLResponse)?.statusCode ?? 0)"
                }
            }
        }.resume()
    }

    /// 从 App 里直接改画面参数（服务端会热下发给广播扩展）
    func applyFrameConfig(_ body: FrameCfgBody) {
        post(path: "/api/v1/ios/\(SharedConfig.deviceName)/config", body: body) { [weak self] data in
            guard let self else { return }
            if let data, let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let applied = obj["data"] as? [String: Any] {
                let fps = applied["fps"] as? Int ?? body.fps
                let w = applied["maxWidth"] as? Int ?? body.maxWidth
                self.flash("已应用：\(w)p · \(fps)fps")
            } else {
                self.flash("参数已发送")
            }
            self.refresh()
        }
    }

    func setLowLatency() {
        applyFrameConfig(FrameCfgBody(fps: 15, maxWidth: 400, jpegQuality: 0.35, codec: "auto"))
    }

    func setBalanced() {
        applyFrameConfig(FrameCfgBody(fps: 20, maxWidth: 480, jpegQuality: 0.45, codec: "auto"))
    }

    func setSharp() {
        applyFrameConfig(FrameCfgBody(fps: 30, maxWidth: 600, jpegQuality: 0.55, codec: "auto"))
    }

    func scanExtensions() {
        var ids: [String] = []
        if let dir = Bundle.main.builtInPlugInsURL,
           let items = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) {
            for item in items where item.pathExtension.lowercased() == "appex" {
                if let id = Bundle(url: item)?.bundleIdentifier {
                    ids.append(id)
                }
            }
        }
        foundExts = ids.sorted()
        broadcastExt = ids.contains("com.wxai.bridge.broadcast")
        keyboardExt = ids.contains("com.wxai.bridge.keyboard")
        appGroupOK = SharedConfig.appGroupAvailable
    }

    func stop() {
        timer?.invalidate()
        timer = nil
        UIApplication.shared.isIdleTimerDisabled = false
    }

    // MARK: 读取

    func refresh() {
        let dev = SharedConfig.deviceName.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed)
            ?? "iphone12"
        get(path: "/api/v1/ios/\(dev)/status", as: IosStatus.self) { [weak self] value in
            if let value { self?.ios = value }
        }
        get(path: "/api/v1/control/status", as: ControlData.self) { [weak self] value in
            self?.control = value
        }
    }

    func loadProfile() {
        get(path: "/api/v1/ios/profile", as: IosProfile.self) { [weak self] value in
            if let value { self?.profile = value }
        }
    }

    func loadFeatures() {
        get(path: "/api/v1/ios/features", as: IosFeatures.self) { [weak self] value in
            if let value { self?.features = value }
        }
    }

    func loadLogs() {
        get(path: "/api/v1/logs?limit=120", as: [LogItem].self) { [weak self] value in
            if let value { self?.logs = value }
        }
    }

    func loadQueue() {
        guard let base = baseURL, let url = URL(string: "\(base.absoluteString)/api/v1/inspect/queue") else { return }
        var req = URLRequest(url: url)
        req.timeoutInterval = 4
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { [weak self] data, _, err in
            guard err == nil, let data,
                  let resp = try? JSONDecoder().decode(QueueResponse.self, from: data) else { return }
            DispatchQueue.main.async { self?.queueCounts = resp.summary }
        }.resume()
    }

    // MARK: 写入

    func saveProfile() {
        put(path: "/api/v1/ios/profile", body: profile) { [weak self] in
            self?.flash("校准已保存 · agent 自动热加载")
        }
    }

    func saveFeatures() {
        put(path: "/api/v1/ios/features", body: features) { [weak self] in
            self?.flash("特征坐标已保存")
        }
    }

    func autofit() {
        post(path: "/api/v1/ios/autofit", body: [String: String]()) { [weak self] data in
            guard let self, let data else { return }
            if let p = try? JSONDecoder().decode(AutofitResult.self, from: data) {
                if let profile = p.profile { self.profile = profile }
                if let features = p.features { self.features = features }
                self.flash("已根据当前画面自动适配（可再微调）")
            }
        }
    }

    func testConnection(completion: ((Bool) -> Void)? = nil) {
        guard let url = URL(string: "\(baseURL?.absoluteString ?? "")/api/v1/ios/status") else {
            flash("地址无效")
            completion?(false)
            return
        }
        var req = URLRequest(url: url)
        req.timeoutInterval = 5
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { [weak self] _, resp, err in
            let ok = (err == nil) && ((resp as? HTTPURLResponse)?.statusCode == 200)
            DispatchQueue.main.async {
                self?.flash(ok ? "PC 在线 · \(SharedConfig.host):\(SharedConfig.port)" : "连接失败 · 检查 IP/端口/防火墙")
                completion?(ok)
            }
        }.resume()
    }

    // MARK: 网络封装

    private func get<T: Decodable>(path: String, as type: T.Type, done: @escaping (T?) -> Void) {
        guard let url = URL(string: "\(baseURL?.absoluteString ?? "")\(path)") else { return }
        var req = URLRequest(url: url)
        req.timeoutInterval = 4
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { data, _, err in
            guard err == nil, let data else { return }
            let value = try? JSONDecoder().decode(Envelope<T>.self, from: data).data
            DispatchQueue.main.async { done(value) }
        }.resume()
    }

    private func put<T: Encodable>(path: String, body: T, done: (() -> Void)?) {
        send(method: "PUT", path: path, body: body, done: done)
    }

    private func post<T: Encodable>(path: String, body: T, done: ((Data?) -> Void)?) {
        guard let url = URL(string: "\(baseURL?.absoluteString ?? "")\(path)"),
              let payload = try? JSONEncoder().encode(body) else {
            done?(nil)
            return
        }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.timeoutInterval = 12
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = payload
        URLSession.shared.dataTask(with: req) { data, _, _ in
            DispatchQueue.main.async { done?(data) }
        }.resume()
    }

    private func send<T: Encodable>(method: String, path: String, body: T, done: (() -> Void)?) {
        guard let url = URL(string: "\(baseURL?.absoluteString ?? "")\(path)"),
              let payload = try? JSONEncoder().encode(body) else {
            done?()
            return
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = 8
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = payload
        URLSession.shared.dataTask(with: req) { [weak self] _, resp, err in
            DispatchQueue.main.async {
                if let err { self?.lastError = err.localizedDescription }
                else if let http = resp as? HTTPURLResponse, http.statusCode >= 400 {
                    self?.lastError = "HTTP \(http.statusCode)"
                }
                done?()
            }
        }.resume()
    }

    private func flash(_ message: String) {
        toast = message
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.4) { [weak self] in
            if self?.toast == message { self?.toast = nil }
        }
    }
}

struct AutofitResult: Decodable {
    var profile: IosProfile?
    var features: IosFeatures?
}
