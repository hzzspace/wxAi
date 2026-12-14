import SwiftUI

struct DashboardView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var trigger: BroadcastTrigger

    private var ios: IosStatus? { model.ios }
    private var services: ServiceStatus? { model.control?.services }
    private var agent: AgentStatus? { model.control?.agent }

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                PageHeader(
                    title: "概览",
                    subtitle: "手机只发画面 + 写键盘 · OCR 与 AI 在 PC · 不录像",
                    trailing: AnyView(
                        Pill(
                            text: model.streaming ? "推流中" : "未推流",
                            color: model.streaming ? Brand.success : .secondary,
                            icon: model.streaming ? "dot.radiowaves.left.and.right" : "pause.fill"
                        )
                    )
                )

                heroCard
                metricsGrid
                stepsCard
                queueCard
                broadcastCard

                if !warnings.isEmpty {
                    warningsCard
                }

                servicesCard
            }
            .padding(16)
        }
    }

    // MARK: - 顶部状态

    private var stateTitle: String {
        if model.streaming { return "正在推流" }
        if model.pcReachable == true { return "PC 已连接" }
        if model.pcReachable == false { return "连不上 PC" }
        return "正在检测…"
    }

    private var stateSubtitle: String {
        if model.streaming {
            return "画面正在送往 PC。切回微信、停在会话列表即可自动巡检。"
        }
        if model.pcReachable == true {
            return "点下方「一键开始广播」，在系统弹窗里选 wxAi Broadcast，再点「开始直播」。"
        }
        if model.pcReachable == false {
            return "手机和 PC 要连同一个 WiFi；在设置里确认 PC IP 是 192.168.1.2，端口 8000。"
        }
        return "正在连接 \(SharedConfig.host):\(SharedConfig.port)…"
    }

    private var stateColor: Color {
        if model.streaming { return Brand.success }
        if model.pcReachable == false { return Brand.danger }
        return Brand.primary
    }

    private var heroCard: some View {
        Card {
            HStack(alignment: .top, spacing: 14) {
                ZStack {
                    Circle()
                        .fill(stateColor.opacity(0.14))
                        .frame(width: 54, height: 54)
                    Image(systemName: model.streaming ? "dot.radiowaves.left.and.right" : "iphone")
                        .font(.system(size: 22, weight: .semibold))
                        .foregroundColor(stateColor)
                }
                VStack(alignment: .leading, spacing: 6) {
                    Text(stateTitle)
                        .font(.system(size: 26, weight: .bold, design: .rounded))
                        .foregroundColor(model.streaming ? Brand.success : .primary)
                    Text(stateSubtitle)
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 6) {
                        dotPill("PC", ok: model.pcReachable == true, warn: model.pcReachable == nil)
                        dotPill("广播", ok: model.ext.available ? (model.ext.active && model.ext.ws) : model.live,
                                warn: !model.ext.available)
                        dotPill("键盘", ok: (ios?.keyboardClients ?? 0) > 0, warn: false)
                        dotPill("巡检", ok: agent?.online == true, warn: false)
                    }
                }
                Spacer(minLength: 0)
            }
            Divider().opacity(0.35)
            HStack {
                Text("\(SharedConfig.deviceName) · v\(appVersion)")
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundColor(.secondary)
                Spacer()
                if let rtt = model.pcRttMs {
                    Text("PC 往返 \(rtt)ms")
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(rtt < 120 ? Brand.success : Brand.warning)
                }
            }
        }
    }

    private func dotPill(_ name: String, ok: Bool, warn: Bool) -> some View {
        HStack(spacing: 4) {
            Circle()
                .fill(ok ? Brand.success : (warn ? Brand.warning : Color(.systemGray4)))
                .frame(width: 6, height: 6)
            Text(name)
                .font(.system(size: 11, weight: .medium))
                .foregroundColor(ok ? .primary : .secondary)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .background(Color(.tertiarySystemFill))
        .clipShape(Capsule())
    }

    private var appVersion: String {
        let v = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
        let b = Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "?"
        return "\(v) (\(b))"
    }

    // MARK: - 指标

    private var metricsGrid: some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
            StatTile(
                label: "排队延迟",
                value: latencyValue,
                sub: latencySub,
                tint: latencyTint,
                icon: "timer"
            )
            StatTile(
                label: "实际帧率",
                value: fpsValue,
                sub: fpsSub,
                tint: Brand.primary,
                icon: "speedometer"
            )
            StatTile(
                label: "画质",
                value: model.qualityText,
                sub: codecSub,
                tint: Brand.purple,
                icon: "rectangle.compress.vertical"
            )
            StatTile(
                label: "流量",
                value: model.trafficText,
                sub: "单帧 \(jpegKBText)",
                tint: Brand.warning,
                icon: "antenna.radiowaves.left.and.right"
            )
        }
    }

    private var latencyValue: String {
        guard let ms = model.latencyMs else { return "—" }
        return "\(ms) ms"
    }

    private var latencySub: String {
        guard let ms = model.latencyMs else {
            return model.streaming ? "等待第一帧" : "未开始"
        }
        if ms < 80 { return "实时，没有积压" }
        if ms < 250 { return "轻微积压" }
        return "积压偏高，已自动降码率"
    }

    private var latencyTint: Color {
        guard let ms = model.latencyMs else { return .secondary }
        if ms < 100 { return Brand.success }
        if ms < 300 { return Brand.warning }
        return Brand.danger
    }

    private var fpsValue: String {
        if model.ext.available && model.ext.active && model.ext.fps > 0 {
            return "\(model.ext.fps) fps"
        }
        if let f = ios?.applied?.fps { return "\(f) fps" }
        return "—"
    }

    private var fpsSub: String {
        if model.ext.available && model.ext.encodeMs > 0 {
            return "编码 \(model.ext.encodeMs)ms / 帧"
        }
        return model.streaming ? "以 PC 收到为准" : "以目标值为准"
    }

    private var codecSub: String {
        let codec = (ios?.applied?.codec ?? model.ext.codec).uppercased()
        if let level = ios?.adaptive?.level, level > 0 {
            return "\(codec) · 自动降档 L\(level)"
        }
        return codec
    }

    private var jpegKBText: String {
        guard let kb = ios?.jpegBytes, kb > 0 else { return "—" }
        return "\(kb / 1024) KB"
    }

    // MARK: - 四步链路

    private var stepsCard: some View {
        Card("链路自检") {
            StepRow(
                index: 1,
                ok: model.pcReachable == true,
                title: "PC 连接",
                detail: model.pcReachable == true
                    ? "\(SharedConfig.host):\(SharedConfig.port) · 往返 \(model.pcRttMs ?? 0)ms"
                    : (model.pcError ?? "连不上，检查 IP / WiFi / 防火墙")
            )
            StepRow(
                index: 2,
                ok: model.ext.available ? (model.ext.active && model.ext.ws) : model.live,
                title: "屏幕广播",
                detail: broadcastDetail
            )
            StepRow(
                index: 3,
                ok: (ios?.keyboardClients ?? 0) > 0,
                title: "键盘扩展",
                detail: (ios?.keyboardClients ?? 0) > 0
                    ? "\(ios?.keyboardClients ?? 0) 个客户端已连"
                    : "微信输入框切到 wxAi Keyboard（需完全访问）"
            )
            StepRow(
                index: 4,
                ok: agent?.online == true,
                title: "自动巡检",
                detail: agent?.online == true
                    ? "Agent 在线 · \(agent?.dryRun == false ? "真实发送" : "dry-run 只记录")"
                    : "PC 上启动 agent 后自动接管"
            )
            if model.ext.available && model.ext.active {
                HStack(spacing: 10) {
                    Text("已发 \(model.ext.frames) 帧")
                    Text("·")
                    Text("回执超时 \(model.ext.ackTimeouts)")
                    if model.ext.width > 0 {
                        Text("·")
                        Text("\(model.ext.width)×\(model.ext.height)")
                    }
                }
                .font(.system(size: 11, design: .monospaced))
                .foregroundColor(.secondary)
            }
        }
    }

    private var broadcastDetail: String {
        if !model.appGroupOK {
            return model.live ? "PC 正在收帧（App Group 不可用，只能看 PC 端）" : "未推流"
        }
        if model.ext.active && model.ext.ws { return "wxAi Broadcast 推流中" }
        if model.ext.active && !model.ext.ws { return "广播已开，但连不上 PC" }
        return "未开始 → 点下方「一键开始广播」"
    }

    // MARK: - 广播操作

    private var queueCard: some View {
        Card("巡检队列") {
            HStack(spacing: 12) {
                queueMetric("待处理", model.queueCounts?.pending ?? 0, Brand.warning)
                queueMetric("处理中", model.queueCounts?.running ?? 0, Brand.primary)
                queueMetric("已完成", model.queueCounts?.done ?? 0, Brand.success)
                queueMetric("失败", model.queueCounts?.failed ?? 0, Brand.danger)
            }
            HStack(spacing: 8) {
                Circle()
                    .fill(agent?.online == true ? Brand.success : Color(.systemGray4))
                    .frame(width: 7, height: 7)
                Text(agent?.online == true
                     ? "Agent 在线 · \(agent?.dryRun == false ? "真实发送" : "dry-run 只记录")"
                     : "Agent 离线：PC 上启动 agent 后自动接管")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                Spacer()
                Button {
                    AppLinks.openConsole()
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "macwindow")
                        Text("控制台")
                    }
                    .font(.system(size: 12, weight: .semibold))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Brand.purple.opacity(0.12))
                    .foregroundColor(Brand.purple)
                    .clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func queueMetric(_ label: String, _ value: Int, _ tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.system(size: 11)).foregroundColor(.secondary)
            Text("\(value)")
                .font(.system(size: 22, weight: .bold, design: .rounded))
                .foregroundColor(value > 0 ? tint : .secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var broadcastCard: some View {
        Card("屏幕广播") {
            Text(model.streaming
                 ? "广播已开启。现在切回微信，停在「消息列表」即可自动巡检 @。"
                 : "① 点「一键开始广播」 ② 系统弹窗选 wxAi Broadcast ③ 点「开始直播」。")
                .font(.system(size: 13))
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 16) {
                ZStack {
                    RoundedRectangle(cornerRadius: 20, style: .continuous)
                        .fill(Brand.primary.opacity(0.10))
                        .frame(width: 92, height: 92)
                    BroadcastPickerView(trigger: trigger)
                        .frame(width: 84, height: 84)
                }
                VStack(spacing: 10) {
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

            if !model.broadcastExt {
                Label("广播扩展未检测到：SideStore 经常丢扩展，请重装或换签名工具。",
                      systemImage: "exclamationmark.triangle.fill")
                    .font(.system(size: 12))
                    .foregroundColor(Brand.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Label("锁屏 / 低电量模式会中断广播：设置 → 显示与亮度 → 自动锁定 → 永不。",
                  systemImage: "lock.open")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            Divider().opacity(0.35)
            HStack {
                Text("画质预设").font(.system(size: 12)).foregroundColor(.secondary)
                Spacer()
                presetButton("流畅", fps: 15, width: 400, quality: 0.35)
                presetButton("均衡", fps: 20, width: 480, quality: 0.45)
                presetButton("清晰", fps: 30, width: 600, quality: 0.55)
            }
            Text("延迟由 PC 自动调节：积压就降码率，稳定后自动升回来。")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
        }
    }

    private func presetButton(_ title: String, fps: Int, width: Int, quality: Double) -> some View {
        let active = (ios?.applied?.fps ?? 0) == fps && (ios?.applied?.maxWidth ?? 0) == width
        return Button {
            model.applyFrameConfig(FrameCfgBody(fps: fps, maxWidth: width, jpegQuality: quality, codec: "jpeg"))
        } label: {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(active ? Brand.primary : Color(.tertiarySystemFill))
                .foregroundColor(active ? .white : .primary)
                .clipShape(Capsule())
        }
        .buttonStyle(.plain)
    }

    // MARK: - 问题提示

    private var warnings: [String] {
        var out: [String] = []
        if !model.appGroupOK {
            out.append("App Group 不可用：广播扩展的真实状态看不到，只能以 PC 端为准。重装时请保留 App Group 权限。")
        }
        if !model.broadcastExt {
            out.append("没有找到广播扩展，无法推流。用 Sideloadly / 带扩展签名的 SideStore 重装这个包。")
        }
        if !model.keyboardExt {
            out.append("没有找到键盘扩展，微信里无法自动输入。请重装完整包。")
        }
        if !model.ext.lastError.isEmpty {
            out.append("广播扩展报错：\(model.ext.lastError)")
        }
        if model.ext.available && model.ext.active && !model.ext.ws {
            out.append("广播在跑但 WebSocket 没连上：检查 PC 的 8000 端口是否被 Windows 防火墙拦住。")
        }
        if model.ext.available, model.ext.active, model.ext.frames > 0,
           let age = model.ext.frameAge, age > 10 {
            out.append("广播扩展已经 \(Int(age)) 秒没有发帧：可能被系统回收，回到控制中心重新开始广播。")
        }
        if let ms = model.latencyMs, ms > 800 {
            out.append("延迟 \(ms)ms 仍然偏高：把手机靠近路由器、优先 5GHz；或再点「流畅」。")
        }
        if ios?.h264Unsupported == true {
            out.append("当前安装的广播扩展是旧版（只支持 JPEG）。H.264 需要重新构建安装新版扩展。")
        }
        if model.pcReachable == false {
            out.append("连不上 PC：\(model.pcError ?? "网络不通")。确认同一 WiFi、IP 正确、控制台已启动。")
        }
        return out
    }

    private var warningsCard: some View {
        Card("需要处理") {
            ForEach(Array(warnings.enumerated()), id: \.offset) { _, text in
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: 12))
                        .foregroundColor(Brand.warning)
                        .padding(.top, 2)
                    Text(text)
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            HStack(spacing: 10) {
                ActionButton(title: "重新检测", icon: "arrow.clockwise", tint: Brand.primary, filled: false) {
                    model.ping()
                    model.refresh()
                    model.refreshExt()
                }
                ActionButton(title: "打开系统设置", icon: "gearshape", tint: .secondary, filled: false) {
                    AppLinks.openSettings()
                }
            }
        }
    }

    // MARK: - 服务

    private var servicesCard: some View {
        Card("PC 服务") {
            HStack(spacing: 8) {
                serviceDot("Orchestrator", services?.orchestrator ?? (model.pcReachable == true))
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

private struct StepRow: View {
    var index: Int
    var ok: Bool
    var title: String
    var detail: String

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            ZStack {
                Circle()
                    .fill(ok ? Brand.success.opacity(0.14) : Color(.tertiarySystemFill))
                    .frame(width: 24, height: 24)
                if ok {
                    Image(systemName: "checkmark")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundColor(Brand.success)
                } else {
                    Text("\(index)")
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .foregroundColor(.secondary)
                }
            }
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
