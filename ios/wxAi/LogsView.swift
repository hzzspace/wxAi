import SwiftUI

struct LogsView: View {
    @ObservedObject var model: AppModel
    @State private var filter: Int = 0  // 0 全部 1 WARN+ 2 ERROR

    private var filtered: [LogItem] {
        switch filter {
        case 1: return model.logs.filter { $0.level == "WARN" || $0.level == "ERROR" || $0.level == "CRITICAL" }
        case 2: return model.logs.filter { $0.level == "ERROR" || $0.level == "CRITICAL" }
        default: return model.logs
        }
    }

    var body: some View {
        VStack(spacing: 12) {
            PageHeader(
                title: "日志",
                subtitle: "与 PC 控制台同一套实时日志",
                trailing: AnyView(
                    ActionButton(title: "刷新", icon: "arrow.clockwise",
                                 tint: Brand.primary, filled: false) {
                        model.loadLogs()
                    }
                    .frame(width: 92)
                )
            )
            .padding(.horizontal, 16)
            .padding(.top, 16)

            Picker("过滤", selection: $filter) {
                Text("全部 \(model.logs.count)").tag(0)
                Text("告警").tag(1)
                Text("错误").tag(2)
            }
            .pickerStyle(.segmented)
            .padding(.horizontal, 16)

            if filtered.isEmpty {
                Spacer()
                VStack(spacing: 8) {
                    Image(systemName: "text.alignleft")
                        .font(.system(size: 34))
                        .foregroundColor(.secondary.opacity(0.5))
                    Text(model.logs.isEmpty ? "暂无日志 · 启动 agent 后实时显示" : "当前筛选无日志")
                        .font(.system(size: 13))
                        .foregroundColor(.secondary)
                }
                Spacer()
            } else {
                ScrollView {
                    LazyVStack(spacing: 8) {
                        ForEach(filtered) { log in
                            row(log)
                        }
                    }
                    .padding(.horizontal, 16)
                    .padding(.bottom, 16)
                }
            }
        }
        .background(Brand.bg.ignoresSafeArea())
    }

    private func row(_ log: LogItem) -> some View {
        HStack(alignment: .top, spacing: 10) {
            RoundedRectangle(cornerRadius: 2)
                .fill(color(log.level))
                .frame(width: 3)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(time(log))
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(.secondary)
                    Text(log.node)
                        .font(.system(size: 10, weight: .semibold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(color(log.level).opacity(0.14))
                        .foregroundColor(color(log.level))
                        .clipShape(Capsule())
                    Spacer()
                    Text(log.level)
                        .font(.system(size: 9, weight: .bold))
                        .foregroundColor(color(log.level))
                }
                Text(log.msg)
                    .font(.system(size: 12))
                    .foregroundColor(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Brand.card)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private func color(_ level: String) -> Color {
        switch level {
        case "ERROR", "CRITICAL": return Brand.danger
        case "WARN": return Brand.warning
        case "DEBUG": return .secondary
        default: return Brand.primary
        }
    }

    private func time(_ log: LogItem) -> String {
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        return f.string(from: log.date)
    }
}
