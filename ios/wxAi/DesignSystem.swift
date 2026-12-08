import SwiftUI

// MARK: - 品牌色（与 PC 控制台一致）

enum Brand {
    static let primary = Color(red: 0.20, green: 0.44, blue: 1.0)   // #3370ff
    static let success = Color(red: 0.00, green: 0.71, blue: 0.16)  // #00b42a
    static let warning = Color(red: 1.00, green: 0.49, blue: 0.00)  // #ff7d00
    static let danger = Color(red: 0.96, green: 0.25, blue: 0.25)   // #f53f3f
    static let purple = Color(red: 0.45, green: 0.18, blue: 0.82)

    static var bg: Color { Color(.systemGroupedBackground) }
    static var card: Color { Color(.secondarySystemGroupedBackground) }
    static var hairline: Color { Color(.separator).opacity(0.5) }
}

extension Color {
    init(hex: UInt32) {
        self.init(
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255
        )
    }
}

// MARK: - 卡片

struct Card<Content: View>: View {
    var title: String?
    var trailing: AnyView?
    var content: Content

    init(_ title: String? = nil,
         trailing: AnyView? = nil,
         @ViewBuilder content: () -> Content) {
        self.title = title
        self.trailing = trailing
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if title != nil || trailing != nil {
                HStack {
                    if let title {
                        Text(title).font(.system(size: 15, weight: .semibold))
                    }
                    Spacer()
                    if let trailing { trailing }
                }
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Brand.card)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(Brand.hairline, lineWidth: 0.5)
        )
    }
}

// MARK: - 状态标签

struct Pill: View {
    var text: String
    var color: Color
    var icon: String?

    var body: some View {
        HStack(spacing: 4) {
            if let icon { Image(systemName: icon).font(.system(size: 10, weight: .bold)) }
            Text(text).font(.system(size: 12, weight: .semibold))
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(color.opacity(0.14))
        .foregroundColor(color)
        .clipShape(Capsule())
    }
}

// MARK: - 指标块

struct StatTile: View {
    var label: String
    var value: String
    var sub: String?
    var tint: Color = .primary
    var icon: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                if let icon {
                    Image(systemName: icon)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(tint)
                }
                Text(label)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
            }
            Text(value)
                .font(.system(size: 24, weight: .bold, design: .rounded))
                .foregroundColor(.primary)
            if let sub {
                Text(sub).font(.system(size: 11)).foregroundColor(.secondary)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Brand.card)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Brand.hairline, lineWidth: 0.5)
        )
    }
}

// MARK: - 页面标题

struct PageHeader: View {
    var title: String
    var subtitle: String
    var trailing: AnyView?

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title)
                    .font(.system(size: 24, weight: .bold, design: .rounded))
                Text(subtitle)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
            }
            Spacer()
            if let trailing { trailing }
        }
    }
}

// MARK: - 通用按钮

struct ActionButton: View {
    var title: String
    var icon: String
    var tint: Color = Brand.primary
    var filled: Bool = true
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: icon).font(.system(size: 13, weight: .semibold))
                Text(title).font(.system(size: 14, weight: .semibold))
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .frame(maxWidth: filled ? .infinity : nil)
            .background(filled ? tint : tint.opacity(0.12))
            .foregroundColor(filled ? .white : tint)
            .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}

// MARK: - 滑块行（校准用）

struct SliderRow: View {
    var label: String
    var value: Binding<Double>
    var range: ClosedRange<Double> = 0...1
    var step: Double = 0.005
    var tint: Color = Brand.primary

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(label).font(.system(size: 12)).foregroundColor(.secondary)
                Spacer()
                Text(String(format: "%.3f", value.wrappedValue))
                    .font(.system(size: 12, weight: .medium, design: .monospaced))
                    .foregroundColor(.primary)
            }
            Slider(value: value, in: range, step: step)
                .tint(tint)
        }
    }
}
