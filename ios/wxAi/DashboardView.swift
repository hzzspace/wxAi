import SwiftUI

struct DashboardView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var trigger: BroadcastTrigger

    @AppStorage("fps", store: SharedConfig.defaults) private var fps = 12

    private var ios: IosStatus? { model.ios }
    private var services: ServiceStatus? { model.control?.services }
    private var agent: AgentStatus? { model.control?.agent }

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                PageHeader(
                    title: "概览",
                    subtitle: "iPhone 只发帧/注入键盘 · OCR 与 AI 在 PC · 不落盘",
                    trailing: AnyView(
                        Pill(text: model.live ? "直播中" : "待命",
                             color: model.live ? Brand.success : .secondary,
                             icon: model.live ? "dot.radiowaves.left.and.right" : "pause.fill")
                    )
                )

                statusCard
                broadcastCard
                selfCheckCard
                servicesCard
            }
            .padding(16)
        }
    }

    // MARK: 运行状态

    private var statusCard: some View {
        Card {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(model.live ? "正在推流" : "待命")
                        .font(.system(size: 28, weight: .bold, design: .rounded))
                        .foregroundColor(model.live ? Brand.success : .primary)
                    Text("\(SharedConfig.deviceName) · v\(appVersion)")
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 6) {
                    Pill(text: pcPillText, color: pcColor)
                    Text(frameAge)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundColor(.secondary)
                }
            }
            HStack(spacing: 8) {
                Pill(text: "画面 \(ios?.width ?? 0)×\(ios?.height ?? 0)",
                     color: model.live ? Brand.success : .secondary)
                Pill(text: "键盘 \(ios?.keyboardClients ?? 0)",
                     color: (ios?.keyboardClients ?? 0) > 0 ? Brand.primary : .secondary)
                Pill(text: agent?.dryRun == false ? "LIVE" : "DRY-RUN",
                     color: agent?.dryRun == false ? Brand.warning : Brand.primary)
            }
        }
    }

    private var appVersion: String {
        let v = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
        let b = Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "?"
        return "\(v) (\(b))"
    }

    private var pcPillText: String {
        guard let ios else { return "PC 检测中" }
        return ios.frameConnected == true ? "PC 在线" : "PC 离线"
    }

    private var pcColor: Color {
        guard let ios else { return .orange }
        return ios.frameConnected == true ? Brand.success : Brand.danger
    }

    private var frameAge: String {
        guard let age = ios?.age else { return "无帧" }
        return age < 1 ? "刚刚更新" : String(format: "%.0f 秒前", age)
    }

    // MARK: 屏幕广播

    private var broadcastCard: some View {
        Card("屏幕广播") {
            Text(model.live ? "iPhone 正在向 PC 推送画面，请保持微信「固件群」在前台。"
                            : "点「一键开始广播」，在系统面板里选 wxAi Broadcast → 开始广播。")
                .font(.system(size: 13))
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 14) {
                BroadcastPickerView(trigger: trigger)
                    .frame(width: 84, height: 84)

                VStack(spacing: 8) {
                    ActionButton(title: "一键开始广播",
                                 icon: "dot.radiowaves.left.and.right",
                                 tint: Brand.primary) {
                        trigger.fire()
                    }
                    ActionButton(title: "打开微信",
                                 icon: "message.fill",
                                 tint: Brand.success,
                                 filled: false) {
                        AppLinks.openWeChat()
                    }
                }
            }

            HStack(spacing: 8) {
                Text("画面帧率").font(.system(size: 12)).foregroundColor(.secondary)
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

            if !model.broadcastExt {
                Label("广播扩展未检测到：SideStore 可能没签名扩展，请重装或用 Sideloadly。",
                      systemImage: "exclamationmark.triangle.fill")
                    .font(.system(size: 12))
                    .foregroundColor(Brand.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    // MARK: 安装自检

    private var selfCheckCard: some View {
        Card("安装自检") {
            CheckRow(ok: model.broadcastExt, title: "屏幕广播扩展",
                     detail: model.broadcastExt ? "已安装 · wxAiBroadcast" : "未安装 —— SideStore 可能丢弃了扩展")
            CheckRow(ok: model.keyboardExt, title: "键盘扩展",
                     detail: model.keyboardExt ? "已安装 · wxAiKeyboard" : "未安装 —— 请重新安装")
            CheckRow(ok: model.appGroupOK, title: "App Group",
                     detail: model.appGroupOK
                        ? "可用 · 主 App 与扩展共享配置"
                        : "不可用（免费账号常见）· 扩展使用默认 \(SharedConfig.defaultHost):\(SharedConfig.defaultPort)")
            if !model.foundExts.isEmpty {
                Text("已检测：\(model.foundExts.joined(separator: ", "))")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    // MARK: 服务状态

    private var servicesCard: some View {
        Card("服务状态") {
            HStack(spacing: 8) {
                serviceDot("Orchestrator", services?.orchestrator)
                serviceDot("知识库", services?.kb)
                serviceDot("控制台", services?.console)
                serviceDot("推流", services?.stream)
            }
        }
    }

    private func serviceDot(_ name: String, _ ok: Bool?) -> some View {
        VStack(spacing: 5) {
            Circle()
                .fill((ok ?? false) ? Brand.success : Color(.systemGray4))
                .frame(width: 9, height: 9)
            Text(name).font(.system(size: 10)).foregroundColor(.secondary)
        }
        .frame(maxWidth: .infinity)
    }
}

private struct CheckRow: View {
    var ok: Bool
    var title: String
    var detail: String

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                .foregroundColor(ok ? Brand.success : Brand.danger)
                .font(.system(size: 16))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 14, weight: .medium))
                Text(detail)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
    }
}
