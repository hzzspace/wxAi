import SwiftUI
import UIKit

struct SettingsView: View {
    @ObservedObject var model: AppModel

    @AppStorage("host", store: SharedConfig.defaults) private var host = SharedConfig.defaultHost
    @AppStorage("port", store: SharedConfig.defaults) private var port = SharedConfig.defaultPort
    @AppStorage("token", store: SharedConfig.defaults) private var token = SharedConfig.defaultToken
    @AppStorage("deviceName", store: SharedConfig.defaults) private var deviceName = "iphone12"

    @AppStorage("fps", store: SharedConfig.defaults) private var fps = 30
    @AppStorage("maxWidth", store: SharedConfig.defaults) private var maxWidth = 600
    @AppStorage("jpegQuality", store: SharedConfig.defaults) private var jpegQuality = 0.52

    @AppStorage("cropX", store: SharedConfig.defaults) private var cropX = 0.0
    @AppStorage("cropY", store: SharedConfig.defaults) private var cropY = 0.0
    @AppStorage("cropW", store: SharedConfig.defaults) private var cropW = 1.0
    @AppStorage("cropH", store: SharedConfig.defaults) private var cropH = 1.0

    @State private var message = ""
    @State private var discovering = false

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                PageHeader(title: "设置", subtitle: "连接 PC · 采集参数 · 诊断")

                connectionCard
                extCard
                presetCard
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
            HStack(spacing: 10) {
                ActionButton(title: "测试连接", icon: "wifi", tint: Brand.primary, filled: false) {
                    model.ping()
                }
                ActionButton(
                    title: discovering ? "搜索中…" : "自动发现 PC",
                    icon: "dot.radiowaves.left.and.right",
                    tint: Brand.purple,
                    filled: false
                ) {
                    discover()
                }
                if let rtt = model.pcRttMs {
                    Text(model.pcReachable == true ? "在线 · \(rtt)ms" : "离线")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundColor(model.pcReachable == true ? Brand.success : Brand.danger)
                }
            }
            if !message.isEmpty {
                Text(message)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Divider().opacity(0.35)
            Text("画面推荐用电脑上的 Mirrorfox USB 投屏；键盘扩展仍走 WiFi 连接这台 PC。没有 SIM 卡时不要用个人热点。")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            ActionButton(title: "重置为 WiFi 主机 \(SharedConfig.defaultHost)", icon: "wifi", tint: Brand.primary, filled: false) {
                host = SharedConfig.defaultHost
                port = 8118
                message = "已切回 WiFi 主机：\(host):\(port)，正在验证…"
                model.ping()
            }
        }
    }

    private var extCard: some View {
        Card("广播扩展实时状态") {
            if !model.ext.available {
                Label("App Group 不可用，扩展状态只能看 PC 端。", systemImage: "info.circle")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
            } else {
                statusLine("运行", model.ext.active ? "是" : "否", ok: model.ext.active)
                statusLine("WebSocket", model.ext.ws ? "已连" : "断开", ok: model.ext.ws)
                statusLine("帧率", model.ext.fps > 0 ? "\(model.ext.fps) fps" : "—", ok: model.ext.fps > 0)
                statusLine("分辨率", model.ext.width > 0 ? "\(model.ext.width)×\(model.ext.height)" : "—", ok: model.ext.width > 0)
                statusLine("单帧", model.ext.jpegKB > 0 ? "\(model.ext.jpegKB) KB" : "—", ok: model.ext.jpegKB > 0)
                statusLine("编码耗时", model.ext.encodeMs > 0 ? "\(model.ext.encodeMs)ms" : "—", ok: model.ext.encodeMs < 60)
                statusLine("已发帧", "\(model.ext.frames)", ok: model.ext.frames > 0)
                statusLine("回执超时", "\(model.ext.ackTimeouts)", ok: model.ext.ackTimeouts == 0)
                if let age = model.ext.frameAge {
                    statusLine("最后一帧", String(format: "%.1fs 前", age), ok: age < 3)
                }
                if !model.ext.lastError.isEmpty {
                    Text(model.ext.lastError)
                        .font(.system(size: 11))
                        .foregroundColor(Brand.danger)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let applied = model.ios?.applied {
                Divider().opacity(0.35)
                Text("PC 实际下发：\(applied.maxWidth ?? 0)p · \(applied.fps ?? 0)fps · q\(String(format: "%.2f", applied.jpegQuality ?? 0)) · \(applied.codec ?? "-")")
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundColor(.secondary)
            }
            if let level = model.ios?.adaptive?.level {
                Text("自动码率档位：L\(level)（0 最高）")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
            }
        }
    }

    private var presetCard: some View {
        Card("画质预设（立即生效）") {
            HStack(spacing: 10) {
                ActionButton(title: "流畅", icon: "hare", tint: Brand.success, filled: true) {
                    model.setLowLatency()
                }
                ActionButton(title: "均衡", icon: "equal", tint: Brand.primary, filled: true) {
                    model.setBalanced()
                }
                ActionButton(title: "清晰", icon: "sparkles", tint: Brand.purple, filled: true) {
                    model.setSharp()
                }
            }
            Text("PC 端仍会自动微调：延迟高就降，稳定后升回来。")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
        }
    }

    private func statusLine(_ label: String, _ value: String, ok: Bool) -> some View {
        HStack {
            Circle()
                .fill(ok ? Brand.success : Color(.systemGray4))
                .frame(width: 7, height: 7)
            Text(label).font(.system(size: 13))
            Spacer()
            Text(value)
                .font(.system(size: 12, design: .monospaced))
                .foregroundColor(ok ? .primary : .secondary)
        }
    }

    private func discover() {
        guard !discovering else { return }
        discovering = true
        message = "正在局域网里找 PC…"
        LanDiscovery.find { host, apiPort in
            DispatchQueue.main.async {
                discovering = false
                if let host {
                    self.host = host
                    if let apiPort { self.port = apiPort }
                    message = "已找到 PC：\(host):\(self.port)，正在验证…"
                    model.ping()
                } else {
                    message = "没找到。确认 PC 已启动、手机和 PC 连同一个 WiFi、防火墙放行 8118。"
                }
            }
        }
    }

    private var captureCard: some View {
        Card("默认采集参数（PC 未下发时生效）") {
            HStack {
                Text("画面帧率").font(.system(size: 13))
                Picker("画面帧率", selection: Binding(
                    get: { fps >= 55 ? 3 : fps >= 45 ? 2 : fps >= 35 ? 1 : 0 },
                    set: { fps = [30, 40, 50, 60][$0] }
                )) {
                    Text("低").tag(0)
                    Text("中").tag(1)
                    Text("高").tag(2)
                    Text("超高").tag(3)
                }
                .pickerStyle(.segmented)
            }
            Text("广播开始后，以 PC 控制台下发的参数为准；这里只是没有 PC 时的兜底。")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Picker("最大宽度", selection: $maxWidth) {
                Text("480").tag(480)
                Text("540").tag(540)
                Text("600").tag(600)
                Text("720").tag(720)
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
        Card("诊断") {
            ActionButton(title: "重新检测全部状态", icon: "arrow.clockwise", tint: Brand.primary, filled: true) {
                model.ping()
                model.refresh()
                model.refreshExt()
                message = model.ext.available ? "状态已刷新" : "已刷新（App Group 不可用）"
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
            Text("版本 \(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?") (\(Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "?"))")
                .font(.system(size: 11, design: .monospaced))
                .foregroundColor(.secondary)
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
        lines.append("ext active=\(model.ext.active) ws=\(model.ext.ws) fps=\(model.ext.fps) frames=\(model.ext.frames) size=\(model.ext.width)x\(model.ext.height) kb=\(model.ext.jpegKB) codec=\(model.ext.codec) encodeMs=\(model.ext.encodeMs) ackTimeouts=\(model.ext.ackTimeouts)")
        lines.append("extError=\(model.ext.lastError)")
        lines.append("pcReachable=\(String(describing: model.pcReachable)) rtt=\(String(describing: model.pcRttMs))")
        lines.append("applied=\(String(describing: model.ios?.applied)) adaptive=\(String(describing: model.ios?.adaptive))")
        lines.append("exts=\(model.foundExts.joined(separator: ","))")
        return lines.joined(separator: "\n")
    }
}
