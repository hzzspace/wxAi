import SwiftUI
import UIKit

struct SettingsView: View {
    @ObservedObject var model: AppModel

    @AppStorage("host", store: SharedConfig.defaults) private var host = SharedConfig.defaultHost
    @AppStorage("port", store: SharedConfig.defaults) private var port = SharedConfig.defaultPort
    @AppStorage("token", store: SharedConfig.defaults) private var token = SharedConfig.defaultToken
    @AppStorage("deviceName", store: SharedConfig.defaults) private var deviceName = "iphone12"

    @AppStorage("fps", store: SharedConfig.defaults) private var fps = 12
    @AppStorage("maxWidth", store: SharedConfig.defaults) private var maxWidth = 640
    @AppStorage("jpegQuality", store: SharedConfig.defaults) private var jpegQuality = 0.6

    @AppStorage("cropX", store: SharedConfig.defaults) private var cropX = 0.0
    @AppStorage("cropY", store: SharedConfig.defaults) private var cropY = 0.0
    @AppStorage("cropW", store: SharedConfig.defaults) private var cropW = 1.0
    @AppStorage("cropH", store: SharedConfig.defaults) private var cropH = 1.0

    @State private var message = ""

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                PageHeader(title: "设置", subtitle: "连接 PC · 采集参数 · 诊断")

                connectionCard
                captureCard
                actionsCard
                aboutCard
            }
            .padding(16)
        }
    }

    private var connectionCard: some View {
        Card("连接") {
            field("PC IP", text: $host, keyboard: .numbersAndPunctuation)
            field("端口", text: Binding(
                get: { String(port) },
                set: { port = Int($0) ?? port }
            ), keyboard: .numberPad)
            field("Token", text: $token, keyboard: .default)
            field("设备名", text: $deviceName, keyboard: .default)
            Text("当前：\(SharedConfig.host):\(SharedConfig.port) · token \(SharedConfig.token)")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
        }
    }

    private var captureCard: some View {
        Card("采集") {
            HStack {
                Text("画面帧率").font(.system(size: 13))
                Picker("画面帧率", selection: Binding(
                    get: { fps >= 24 ? 3 : fps >= 12 ? 2 : fps >= 6 ? 1 : 0 },
                    set: { fps = [6, 12, 24, 30][$0] }
                )) {
                    Text("低").tag(0)
                    Text("中").tag(1)
                    Text("高").tag(2)
                    Text("超高").tag(3)
                }
                .pickerStyle(.segmented)
            }
            Text("低 = 6fps · 中 = 12fps · 高 = 24fps · 超高 = 30fps")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
            Picker("最大宽度", selection: $maxWidth) {
                Text("540").tag(540)
                Text("640").tag(640)
                Text("720").tag(720)
                Text("1080").tag(1080)
            }
            .pickerStyle(.segmented)
            HStack {
                Text("JPEG 质量").font(.system(size: 13))
                Slider(value: $jpegQuality, in: 0.3...0.9, step: 0.05).tint(Brand.primary)
                Text(String(format: "%.2f", jpegQuality))
                    .font(.system(size: 12, design: .monospaced))
                    .frame(width: 40)
            }
            Divider().opacity(0.4)
            Text("聊天区裁剪（归一化 0~1，一般用默认全屏）")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
            SliderRow(label: "X", value: $cropX)
            SliderRow(label: "Y", value: $cropY)
            SliderRow(label: "W", value: $cropW)
            SliderRow(label: "H", value: $cropH)
        }
    }

    private var actionsCard: some View {
        Card("操作") {
            ActionButton(title: "测试 PC 连接", icon: "wifi", tint: Brand.primary, filled: true) {
                model.testConnection { ok in
                    message = ok ? "PC 在线 · \(SharedConfig.host):\(SharedConfig.port)" : "连接失败 · 检查 IP/端口"
                }
            }
            ActionButton(title: "复制诊断", icon: "doc.on.doc", tint: Brand.purple, filled: false) {
                UIPasteboard.general.string = diagnostics()
                message = "诊断已复制到剪贴板"
            }
            ActionButton(title: "打开 iOS 设置", icon: "gearshape", tint: .secondary, filled: false) {
                AppLinks.openSettings()
            }
            if !message.isEmpty {
                Text(message).font(.system(size: 12)).foregroundColor(.secondary)
            }
            if let err = model.lastError, !err.isEmpty {
                Text("错误：\(err)").font(.system(size: 12)).foregroundColor(Brand.danger)
            }
        }
    }

    private var aboutCard: some View {
        Card("关于") {
            Text("wxAi Bridge · iPhone 瘦客户端")
                .font(.system(size: 13, weight: .medium))
            Text("本 App 不录像、不写文件、不请求相册权限。iPhone 只负责发帧和键盘写入，OCR/AI 全部在 PC 完成。")
                .font(.system(size: 12))
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func field(_ label: String, text: Binding<String>, keyboard: UIKeyboardType) -> some View {
        HStack(spacing: 10) {
            Text(label).font(.system(size: 13)).frame(width: 64, alignment: .leading)
            TextField(label, text: text)
                .textFieldStyle(.roundedBorder)
                .keyboardType(keyboard)
                .autocapitalization(.none)
                .disableAutocorrection(true)
        }
    }

    private func diagnostics() -> String {
        var lines: [String] = []
        let v = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
        lines.append("wxAi Bridge v\(v)")
        lines.append("host=\(SharedConfig.host) port=\(SharedConfig.port) token=\(SharedConfig.token)")
        lines.append("device=\(SharedConfig.deviceName) live=\(model.live)")
        lines.append("frameConnected=\(String(describing: model.ios?.frameConnected)) seq=\(String(describing: model.ios?.seq))")
        lines.append("keyboardClients=\(model.ios?.keyboardClients ?? 0)")
        lines.append("appGroup=\(model.appGroupOK) broadcastExt=\(model.broadcastExt) keyboardExt=\(model.keyboardExt)")
        lines.append("exts=\(model.foundExts.joined(separator: ","))")
        return lines.joined(separator: "\n")
    }
}
