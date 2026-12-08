import SwiftUI

private struct RegionDef: Identifiable {
    let id: String
    let name: String
    let color: Color
    let keyPath: WritableKeyPath<IosProfile, RectModel>
}

private struct FeatureDef: Identifiable {
    let id: String
    let name: String
    let keyPath: WritableKeyPath<IosFeatures, FeaturePoint>
}

struct CalibrationView: View {
    @ObservedObject var model: AppModel
    @State private var mode: Int = 0  // 0 区域, 1 特征点

    private let regions: [RegionDef] = [
        RegionDef(id: "title", name: "群标题", color: Brand.purple, keyPath: \.title),
        RegionDef(id: "chat", name: "聊天区", color: Brand.success, keyPath: \.chat),
        RegionDef(id: "input", name: "输入框", color: Brand.warning, keyPath: \.input),
    ]

    private let featureDefs: [FeatureDef] = [
        FeatureDef(id: "listBack", name: "列表页 · 返回", keyPath: \.listBack),
        FeatureDef(id: "listItem", name: "列表页 · 项", keyPath: \.listItem),
        FeatureDef(id: "listSearch", name: "列表页 · 搜索", keyPath: \.listSearch),
        FeatureDef(id: "chatBack", name: "聊天页 · 返回", keyPath: \.chatBack),
        FeatureDef(id: "chatInput", name: "聊天页 · 输入框(键盘收起)", keyPath: \.chatInput),
        FeatureDef(id: "chatSend", name: "聊天页 · 发送(键盘收起)", keyPath: \.chatSend),
        FeatureDef(id: "chatInputKb", name: "聊天页 · 输入框(键盘弹出)", keyPath: \.chatInputKb),
        FeatureDef(id: "chatSendKb", name: "聊天页 · 发送(键盘弹出)", keyPath: \.chatSendKb),
        FeatureDef(id: "atBadge", name: "列表页 · @ 角标", keyPath: \.atBadge),
    ]

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                PageHeader(
                    title: "校准",
                    subtitle: "画面叠加预览 · ROI 与微信特征坐标",
                    trailing: AnyView(
                        ActionButton(title: "保存", icon: "checkmark", tint: Brand.primary) {
                            if mode == 0 { model.saveProfile() } else { model.saveFeatures() }
                        }
                        .frame(width: 92)
                    )
                )

                framePreview

                HStack(spacing: 10) {
                    ActionButton(title: "ESP32 辅助自动适配", icon: "wand.and.stars",
                                 tint: Brand.purple, filled: false) {
                        model.autofit()
                    }
                    ActionButton(title: "刷新画面", icon: "arrow.clockwise",
                                 tint: Brand.primary, filled: false) {
                        model.refresh()
                    }
                }

                Picker("模式", selection: $mode) {
                    Text("区域 ROI").tag(0)
                    Text("特征坐标").tag(1)
                }
                .pickerStyle(.segmented)

                if mode == 0 { regionEditor } else { featureEditor }

                Text("提示：键盘弹出前后输入框坐标不同，已分别记录（收起 / 弹出）。保存后 agent 会自动热加载。")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(16)
        }
    }

    // MARK: 画面预览 + 叠加

    private var framePreview: some View {
        let w = CGFloat(model.ios?.width ?? 1170)
        let h = CGFloat(model.ios?.height ?? 2532)
        let aspect = max(0.4, min(1.2, w / max(1, h)))

        return ZStack {
            RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Color.black)

            GeometryReader { geo in
                ZStack(alignment: .topLeading) {
                    if let url = model.frameURL {
                        AsyncImage(url: url) { phase in
                            switch phase {
                            case .success(let image):
                                image.resizable().scaledToFit()
                            default:
                                ProgressView().tint(.white)
                            }
                        }
                    }

                    ForEach(regions) { item in
                        let r = model.profile[keyPath: item.keyPath]
                        regionBox(r, color: item.color, label: item.name, size: geo.size)
                    }

                    if mode == 1 {
                        ForEach(featureDefs) { item in
                            let p = model.features[keyPath: item.keyPath]
                            Circle()
                                .stroke(Color.white, lineWidth: 1.5)
                                .background(Circle().fill(Brand.primary.opacity(0.9)))
                                .frame(width: 9, height: 9)
                                .position(x: p.x * geo.size.width, y: p.y * geo.size.height)
                        }
                    }
                }
            }
        }
        .aspectRatio(aspect, contentMode: .fit)
        .frame(maxHeight: 460)
    }

    private func regionBox(_ r: RectModel, color: Color, label: String, size: CGSize) -> some View {
        ZStack(alignment: .topLeading) {
            Rectangle()
                .stroke(color, lineWidth: 1.5)
                .background(color.opacity(0.10))
            Text(label)
                .font(.system(size: 9, weight: .bold))
                .foregroundColor(.white)
                .padding(.horizontal, 3)
                .background(color)
                .offset(y: -1)
        }
        .frame(width: max(2, r.w * size.width), height: max(2, r.h * size.height))
        .offset(x: r.x * size.width, y: r.y * size.height)
    }

    // MARK: 区域编辑

    private var regionEditor: some View {
        Card("区域 ROI（归一化 0~1）") {
            ForEach(regions) { item in
                let r = model.profile[keyPath: item.keyPath]
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        RoundedRectangle(cornerRadius: 2).fill(item.color).frame(width: 8, height: 8)
                        Text(item.name).font(.system(size: 13, weight: .semibold))
                        Spacer()
                        Text(String(format: "x%.2f y%.2f w%.2f h%.2f", r.x, r.y, r.w, r.h))
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                    }
                    SliderRow(label: "X", value: bindingRect(item.keyPath, \.x), tint: item.color)
                    SliderRow(label: "Y", value: bindingRect(item.keyPath, \.y), tint: item.color)
                    SliderRow(label: "W", value: bindingRect(item.keyPath, \.w), tint: item.color)
                    SliderRow(label: "H", value: bindingRect(item.keyPath, \.h), tint: item.color)
                }
                .padding(.vertical, 4)
            }
        }
    }

    // MARK: 特征点编辑

    private var featureEditor: some View {
        Card("微信特征坐标（归一化 0~1）") {
            ForEach(featureDefs) { item in
                let p = model.features[keyPath: item.keyPath]
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text(item.name).font(.system(size: 13, weight: .semibold))
                        Spacer()
                        Text(String(format: "x%.3f  y%.3f", p.x, p.y))
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                    }
                    SliderRow(label: "X", value: pointBinding(item.keyPath, axisX: true), tint: Brand.primary)
                    SliderRow(label: "Y", value: pointBinding(item.keyPath, axisX: false), tint: Brand.purple)
                }
                .padding(.vertical, 4)
            }
        }
    }

    // MARK: 绑定

    private func bindingRect(
        _ kp: WritableKeyPath<IosProfile, RectModel>,
        _ field: WritableKeyPath<RectModel, Double>
    ) -> Binding<Double> {
        let full = kp.appending(path: field)
        return Binding(
            get: { model.profile[keyPath: full] },
            set: { model.profile[keyPath: full] = $0 }
        )
    }

    private func pointBinding(
        _ kp: WritableKeyPath<IosFeatures, FeaturePoint>,
        axisX: Bool
    ) -> Binding<Double> {
        let field: WritableKeyPath<FeaturePoint, Double> = axisX ? \.x : \.y
        let full = kp.appending(path: field)
        return Binding(
            get: { model.features[keyPath: full] },
            set: { model.features[keyPath: full] = $0 }
        )
    }
}
