import SwiftUI

enum AppTab: String, CaseIterable, Identifiable {
    case overview, calibration, logs, settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .overview: return "概览"
        case .calibration: return "校准"
        case .logs: return "日志"
        case .settings: return "设置"
        }
    }

    var icon: String {
        switch self {
        case .overview: return "waveform.path.ecg"
        case .calibration: return "scope"
        case .logs: return "text.alignleft"
        case .settings: return "gearshape"
        }
    }
}

struct ContentView: View {
    @StateObject private var model = AppModel()
    @State private var tab: AppTab = .overview
    @StateObject private var trigger = BroadcastTrigger()

    var body: some View {
        HStack(spacing: 0) {
            rail
            Divider().opacity(0.4)
            content
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Brand.bg.ignoresSafeArea())
        }
        .background(Brand.bg.ignoresSafeArea())
        .overlay(alignment: .bottom) {
            if let toast = model.toast {
                Text(toast)
                    .font(.system(size: 13, weight: .medium))
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .background(.ultraThinMaterial)
                    .clipShape(Capsule())
                    .shadow(radius: 8, y: 3)
                    .padding(.bottom, 18)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.spring(response: 0.35, dampingFraction: 0.8), value: model.toast)
        .onAppear { model.start() }
        .onDisappear { model.stop() }
    }

    // MARK: 左侧导航栏

    private var rail: some View {
        VStack(spacing: 6) {
            // Logo
            VStack(spacing: 4) {
                Image(systemName: "bolt.fill")
                    .font(.system(size: 18, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 38, height: 38)
                    .background(
                        LinearGradient(colors: [Brand.primary, Brand.purple],
                                       startPoint: .topLeading, endPoint: .bottomTrailing)
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                Text("wxAi")
                    .font(.system(size: 11, weight: .bold, design: .rounded))
                    .foregroundColor(.secondary)
            }
            .padding(.top, 14)
            .padding(.bottom, 10)

            ForEach(AppTab.allCases) { item in
                railButton(item)
            }

            Spacer()

            // 连接指示
            VStack(spacing: 4) {
                Circle()
                    .fill(model.streaming ? Brand.success : Color(.systemGray3))
                    .frame(width: 8, height: 8)
                Text(model.streaming ? "LIVE" : "待命")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundColor(model.streaming ? Brand.success : .secondary)
            }
            .padding(.bottom, 18)
        }
        .frame(width: 84)
        .background(Brand.card.ignoresSafeArea())
    }

    private func railButton(_ item: AppTab) -> some View {
        Button {
            withAnimation(.spring(response: 0.32, dampingFraction: 0.82)) {
                tab = item
            }
        } label: {
            VStack(spacing: 4) {
                Image(systemName: item.icon)
                    .font(.system(size: 18, weight: tab == item ? .semibold : .regular))
                Text(item.title).font(.system(size: 10, weight: .medium))
            }
            .foregroundColor(tab == item ? Brand.primary : .secondary)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 10)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(tab == item ? Brand.primary.opacity(0.12) : .clear)
            )
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 8)
    }

    // MARK: 内容区

    @ViewBuilder
    private var content: some View {
        Group {
            switch tab {
            case .overview:
                DashboardView(model: model, trigger: trigger)
            case .calibration:
                CalibrationView(model: model)
            case .logs:
                LogsView(model: model)
            case .settings:
                SettingsView(model: model)
            }
        }
        .id(tab)
        .transition(.opacity.combined(with: .offset(y: 6)))
    }
}
