import Foundation
import Combine
import SwiftUI

// MARK: - 数据模型

struct IosStatus: Decodable {
    var frameConnected: Bool?
    var keyboardClients: Int?
    var device: String?
    var seq: Int?
    var width: Int?
    var height: Int?
    var age: Double?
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

final class AppModel: ObservableObject {
    @Published var ios: IosStatus?
    @Published var control: ControlData?
    @Published var profile = IosProfile()
    @Published var features = IosFeatures()
    @Published var logs: [LogItem] = []
    @Published var lastError: String?
    @Published var toast: String?

    // 安装自检
    @Published var appGroupOK = SharedConfig.appGroupAvailable
    @Published var broadcastExt = false
    @Published var keyboardExt = false
    @Published var foundExts: [String] = []

    private var timer: Timer?

    var baseURL: URL? {
        let host = SharedConfig.host.trimmingCharacters(in: .whitespaces)
        return URL(string: "http://\(host):\(SharedConfig.port)")
    }

    var live: Bool {
        guard let ios else { return false }
        return (ios.frameConnected ?? false) && (ios.age ?? 999) < 10
    }

    var frameURL: URL? {
        guard var c = URLComponents(url: baseURL ?? URL(string: "http://127.0.0.1")!, resolvingAgainstBaseURL: false)
        else { return nil }
        c.path = "/api/v1/ios/frame.jpg"
        c.queryItems = [URLQueryItem(name: "t", value: String(Int(Date().timeIntervalSince1970)))]
        return c.url
    }

    func start() {
        scanExtensions()
        refresh()
        loadProfile()
        loadFeatures()
        loadLogs()
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 2.5, repeats: true) { [weak self] _ in
            self?.refresh()
            self?.loadLogs()
        }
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
    }

    // MARK: 读取

    func refresh() {
        get(path: "/api/v1/ios/status", as: IosStatus.self) { [weak self] value in
            self?.ios = value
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
