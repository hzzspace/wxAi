import SwiftUI
import UIKit
import ReplayKit
import Foundation

// MARK: - PC status

struct PCStatus: Decodable {
    let frameConnected: Bool?
    let keyboardClients: Int?
    let device: String?
    let seq: Int?
    let width: Int?
    let height: Int?
    let age: Double?
}

private struct PCResponse: Decodable {
    let code: Int?
    let data: PCStatus?
}

// MARK: - Broadcast picker bridge

/// 用系统自带的 RPSystemBroadcastPickerView 直接唤起广播面板。
/// 这样即使「控制中心」的录屏列表还没刷新，也能从 App 内一键开始广播。
final class BroadcastTrigger: ObservableObject {
    fileprivate weak var picker: RPSystemBroadcastPickerView?

    func fire() {
        guard let picker else { return }
        for case let button as UIButton in picker.subviews {
            button.sendActions(for: .touchUpInside)
        }
    }
}

struct BroadcastPickerView: UIViewRepresentable {
    let trigger: BroadcastTrigger

    func makeUIView(context: Context) -> RPSystemBroadcastPickerView {
        let view = RPSystemBroadcastPickerView(frame: CGRect(x: 0, y: 0, width: 72, height: 72))
        view.preferredExtension = "com.wxai.bridge.broadcast"
        view.showsMicrophoneButton = false
        trigger.picker = view
        return view
    }

    func updateUIView(_ uiView: RPSystemBroadcastPickerView, context: Context) {
        uiView.preferredExtension = "com.wxai.bridge.broadcast"
        trigger.picker = uiView
    }
}

// MARK: - Small building blocks

private struct Card<Content: View>: View {
    let title: String
    let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title)
                .font(.system(size: 15, weight: .semibold))
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.secondarySystemGroupedBackground))
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }
}

private struct Pill: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.system(size: 12, weight: .semibold))
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(color.opacity(0.15))
            .foregroundColor(color)
            .clipShape(Capsule())
    }
}

private struct CheckRow: View {
    let ok: Bool
    let title: String
    let detail: String

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                .foregroundColor(ok ? .green : .red)
                .font(.system(size: 16))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 14, weight: .medium))
                Text(detail)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
            }
            Spacer(minLength: 0)
        }
    }
}

private struct StepRow: View {
    let index: Int
    let text: String

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Text("\(index)")
                .font(.system(size: 12, weight: .bold))
                .frame(width: 22, height: 22)
                .background(Color.accentColor.opacity(0.15))
                .foregroundColor(.accentColor)
                .clipShape(Circle())
            Text(text)
                .font(.system(size: 13))
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
    }
}

// MARK: - Main

struct ContentView: View {
    @AppStorage("host", store: SharedConfig.defaults) private var host = SharedConfig.defaultHost
    @AppStorage("port", store: SharedConfig.defaults) private var port = SharedConfig.defaultPort
    @AppStorage("token", store: SharedConfig.defaults) private var token = SharedConfig.defaultToken
    @AppStorage("deviceName", store: SharedConfig.defaults) private var deviceName = "iphone12"

    @AppStorage("fps", store: SharedConfig.defaults) private var fps = 5
    @AppStorage("maxWidth", store: SharedConfig.defaults) private var maxWidth = 720
    @AppStorage("jpegQuality", store: SharedConfig.defaults) private var jpegQuality = 0.60

    @AppStorage("cropX", store: SharedConfig.defaults) private var cropX = 0.0
    @AppStorage("cropY", store: SharedConfig.defaults) private var cropY = 0.0
    @AppStorage("cropW", store: SharedConfig.defaults) private var cropW = 1.0
    @AppStorage("cropH", store: SharedConfig.defaults) private var cropH = 1.0

    @StateObject private var trigger = BroadcastTrigger()

    @State private var pcOnline: Bool?
    @State private var pcStatus: PCStatus?
    @State private var message = ""
    @State private var showConfig = false

    @State private var appGroupOK = SharedConfig.appGroupAvailable
    @State private var broadcastExt = false
    @State private var keyboardExt = false
    @State private var foundExts: [String] = []

    private let ticker = Timer.publish(every: 3, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationView {
            ScrollView {
                VStack(spacing: 14) {
                    headerCard
                    broadcastCard
                    healthCard
                    configCard
                    stepsCard
                }
                .padding(16)
            }
            .background(Color(.systemGroupedBackground).ignoresSafeArea())
            .navigationTitle("wxAi Bridge")
            .navigationBarTitleDisplayMode(.inline)
            .navigationViewStyle(StackNavigationViewStyle())
            .onAppear {
                scanExtensions()
                pollPC()
            }
            .onReceive(ticker) { _ in
                pollPC()
            }
        }
    }

    // MARK: State helpers

    private var live: Bool {
        guard let status = pcStatus else { return false }
        let connected = status.frameConnected ?? false
        let age = status.age ?? 9999
        return connected && age < 10
    }

    private var frameAgeText: String {
        guard let age = pcStatus?.age else { return "无帧" }
        return age < 1 ? "刚刚" : String(format: "%.0f 秒前", age)
    }

    private var baseHost: String {
        var value = host.trimmingCharacters(in: .whitespacesAndNewlines)
        for prefix in ["http://", "https://"] where value.hasPrefix(prefix) {
            value = String(value.dropFirst(prefix.count))
        }
        if let slash = value.firstIndex(of: "/") { value = String(value[..<slash]) }
        if let colon = value.firstIndex(of: ":") { value = String(value[..<colon]) }
        return value
    }

    private var versionText: String {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
        let build = Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "?"
        return "v\(version) (\(build))"
    }

    // MARK: Cards

    private var headerCard: some View {
        Card("运行状态") {
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(live ? "直播中" : "待命")
                        .font(.system(size: 26, weight: .bold, design: .rounded))
                        .foregroundColor(live ? .green : .primary)
                    Text("\(deviceName) · \(versionText)")
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                }
                Spacer()
            }
            HStack(spacing: 8) {
                Pill(text: pcPillText, color: pcPillColor)
                Pill(text: live ? "画面 \(frameAgeText)" : "画面 无", color: live ? .green : .gray)
                Pill(text: "键盘 \(pcStatus?.keyboardClients ?? 0)", color: (pcStatus?.keyboardClients ?? 0) > 0 ? .blue : .gray)
            }
        }
    }

    private var pcPillText: String {
        switch pcOnline {
        case .some(true): return "PC 在线"
        case .some(false): return "PC 离线"
        case .none: return "检测中"
        }
    }

    private var pcPillColor: Color {
        switch pcOnline {
        case .some(true): return .green
        case .some(false): return .red
        case .none: return .orange
        }
    }

    private var broadcastCard: some View {
        Card("屏幕广播") {
            Text(live ? "iPhone 正在向 PC 推送画面。" : "点击下方按钮，选择「wxAi Broadcast」开始系统广播。")
                .font(.system(size: 13))
                .foregroundColor(.secondary)

            HStack(spacing: 16) {
                BroadcastPickerView(trigger: trigger)
                    .frame(width: 72, height: 72)

                VStack(alignment: .leading, spacing: 8) {
                    Button {
                        trigger.fire()
                    } label: {
                        Label("一键开始广播", systemImage: "dot.radiowaves.left.and.right")
                            .font(.system(size: 15, weight: .semibold))
                    }
                    .buttonStyle(.borderedProminent)

                    Button {
                        openWeChat()
                    } label: {
                        Label("打开微信", systemImage: "message.fill")
                            .font(.system(size: 14))
                    }
                    .buttonStyle(.bordered)
                }
                Spacer(minLength: 0)
            }

            if !broadcastExt {
                Text("⚠️ 广播扩展未检测到：SideStore 可能没有签名扩展。请重装本 App，或改用 Sideloadly 安装。")
                    .font(.system(size: 12))
                    .foregroundColor(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if appGroupOK {
                HStack(spacing: 6) {
                    Image(systemName: extWebSocketOK ? "wifi" : "wifi.slash")
                        .foregroundColor(extWebSocketOK ? .green : .gray)
                    Text(extWebSocketOK ? "扩展 WebSocket 已连接" : "扩展 WebSocket 未连接")
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                    if let seq = SharedConfig.status("seq") as? Int, seq > 0 {
                        Text("· 第 \(seq) 帧").font(.system(size: 12)).foregroundColor(.secondary)
                    }
                }
            }
        }
    }

    private var extWebSocketOK: Bool {
        (SharedConfig.status("ws") as? Bool) ?? false
    }

    private var healthCard: some View {
        Card("安装自检") {
            CheckRow(
                ok: broadcastExt,
                title: "屏幕广播扩展",
                detail: broadcastExt ? "已安装 · wxAiBroadcast" : "未安装 —— SideStore 可能丢弃了扩展"
            )
            CheckRow(
                ok: keyboardExt,
                title: "键盘扩展",
                detail: keyboardExt ? "已安装 · wxAiKeyboard" : "未安装 —— 需要重新安装"
            )
            CheckRow(
                ok: appGroupOK,
                title: "App Group",
                detail: appGroupOK
                    ? "可用 · 主 App 与扩展共享配置"
                    : "不可用（免费账号常见）· 扩展使用默认 \(SharedConfig.defaultHost):\(SharedConfig.defaultPort) / \(SharedConfig.defaultToken)"
            )
            if !foundExts.isEmpty {
                Text("已检测扩展：\(foundExts.joined(separator: ", "))")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var configCard: some View {
        Card("连接设置") {
            DisclosureGroup(isExpanded: $showConfig) {
                VStack(spacing: 10) {
                    field("PC IP", text: $host, keyboard: .numbersAndPunctuation)
                    numberField("端口", value: $port)
                    field("Token", text: $token, keyboard: .default)
                    field("设备名", text: $deviceName, keyboard: .default)
                    Stepper("帧率：\(fps) fps", value: $fps, in: 1...15)
                    Picker("最大宽度", selection: $maxWidth) {
                        Text("720").tag(720)
                        Text("1080").tag(1080)
                    }
                    .pickerStyle(.segmented)
                    HStack {
                        Text("JPEG 质量").font(.system(size: 13))
                        Slider(value: $jpegQuality, in: 0.3...0.9, step: 0.05)
                        Text(String(format: "%.2f", jpegQuality))
                            .font(.system(size: 12))
                            .monospacedDigit()
                            .frame(width: 40)
                    }
                    cropEditor
                }
                .padding(.top, 8)
            } label: {
                Text("\(host):\(port) · token \(token) · \(fps) fps / \(maxWidth)px")
                    .font(.system(size: 13, weight: .medium))
            }

            HStack(spacing: 12) {
                Button("测试 PC 连接") { testNow() }
                    .buttonStyle(.bordered)
                Button("复制诊断") { copyDiagnostics() }
                    .buttonStyle(.bordered)
            }

            if !message.isEmpty {
                Text(message)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var cropEditor: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("聊天区裁剪（归一化 0~1，先用默认值）")
                .font(.system(size: 12))
                .foregroundColor(.secondary)
            HStack(spacing: 8) {
                numberField("X", value: $cropX)
                numberField("Y", value: $cropY)
            }
            HStack(spacing: 8) {
                numberField("W", value: $cropW)
                numberField("H", value: $cropH)
            }
        }
    }

    private var stepsCard: some View {
        Card("使用步骤") {
            StepRow(index: 1, text: "点「一键开始广播」，选择 wxAi Broadcast → 开始广播")
            StepRow(index: 2, text: "切回微信「固件群」，保持前台")
            StepRow(index: 3, text: "PC 控制台 http://\(SharedConfig.defaultHost):5173 查看画面与状态")
            StepRow(index: 4, text: "设置 → 通用 → 键盘 → 添加 wxAi Keyboard → 允许完全访问")
            StepRow(index: 5, text: "微信输入框切到 wxAi Keyboard，PC 回复会自动写入")
            Text("本 App 不录像、不写文件、不请求相册权限。")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
                .padding(.top, 2)
        }
    }

    // MARK: Field helpers

    private func field(_ label: String, text: Binding<String>, keyboard: UIKeyboardType) -> some View {
        HStack(spacing: 10) {
            Text(label)
                .font(.system(size: 13))
                .frame(width: 64, alignment: .leading)
            TextField(label, text: text)
                .textFieldStyle(.roundedBorder)
                .keyboardType(keyboard)
                .autocapitalization(.none)
                .disableAutocorrection(true)
        }
    }

    private func numberField(_ label: String, value: Binding<Int>) -> some View {
        HStack(spacing: 10) {
            Text(label)
                .font(.system(size: 13))
                .frame(width: 64, alignment: .leading)
            TextField(label, value: value, format: .number)
                .textFieldStyle(.roundedBorder)
                .keyboardType(.numberPad)
        }
    }

    private func numberField(_ label: String, value: Binding<Double>) -> some View {
        HStack(spacing: 8) {
            Text(label)
                .font(.system(size: 12))
                .foregroundColor(.secondary)
            TextField(label, value: value, format: .number)
                .textFieldStyle(.roundedBorder)
                .keyboardType(.decimalPad)
        }
    }

    // MARK: Actions

    private func scanExtensions() {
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

    private func pollPC() {
        let value = baseHost
        guard !value.isEmpty,
              let url = URL(string: "http://\(value):\(port)/api/v1/ios/status") else { return }
        var request = URLRequest(url: url)
        request.timeoutInterval = 4
        request.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: request) { data, response, error in
            DispatchQueue.main.async {
                guard error == nil,
                      let data,
                      let http = response as? HTTPURLResponse,
                      http.statusCode == 200,
                      let decoded = try? JSONDecoder().decode(PCResponse.self, from: data) else {
                    pcOnline = false
                    return
                }
                pcOnline = true
                pcStatus = decoded.data
            }
        }.resume()
    }

    private func testNow() {
        message = "测试中…"
        pollPC()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) {
            if pcOnline == true {
                message = "PC 在线 · \(baseHost):\(port)"
            } else if pcOnline == false {
                message = "连接失败 · 检查 PC IP / 端口 / 防火墙"
            }
        }
    }

    private func openWeChat() {
        guard let url = URL(string: "weixin://") else { return }
        UIApplication.shared.open(url)
    }

    private func copyDiagnostics() {
        var lines: [String] = []
        lines.append("wxAi Bridge \(versionText)")
        lines.append("host=\(host) port=\(port) token=\(token) device=\(deviceName)")
        lines.append("pcOnline=\(String(describing: pcOnline)) live=\(live) age=\(frameAgeText)")
        lines.append("frameConnected=\(String(describing: pcStatus?.frameConnected)) keyboard=\(String(describing: pcStatus?.keyboardClients))")
        lines.append("appGroup=\(appGroupOK) broadcastExt=\(broadcastExt) keyboardExt=\(keyboardExt)")
        lines.append("exts=\(foundExts.joined(separator: ","))")
        lines.append("extWS=\(extWebSocketOK) seq=\(String(describing: SharedConfig.status("seq")))")
        if let err = SharedConfig.status("lastError") as? String, !err.isEmpty {
            lines.append("lastError=\(err)")
        }
        UIPasteboard.general.string = lines.joined(separator: "\n")
        message = "诊断已复制到剪贴板，可直接粘贴给我"
    }
}
