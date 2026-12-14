import SwiftUI
import ReplayKit
import UIKit

/// 用系统广播选择器直接唤起，绕开控制中心可能未刷新的录屏列表。
final class BroadcastTrigger: ObservableObject {
    fileprivate weak var picker: RPSystemBroadcastPickerView?

    func fire() {
        guard let picker, let button = Self.firstButton(in: picker) else { return }
        button.sendActions(for: .touchUpInside)
    }

    private static func firstButton(in view: UIView) -> UIButton? {
        for sub in view.subviews {
            if let button = sub as? UIButton { return button }
            if let found = firstButton(in: sub) { return found }
        }
        return nil
    }
}

struct BroadcastPickerView: UIViewRepresentable {
    let trigger: BroadcastTrigger

    func makeUIView(context: Context) -> RPSystemBroadcastPickerView {
        let view = RPSystemBroadcastPickerView(frame: CGRect(x: 0, y: 0, width: 84, height: 84))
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

enum AppLinks {
    static func openWeChat() {
        if let url = URL(string: "weixin://"), UIApplication.shared.canOpenURL(url) {
            UIApplication.shared.open(url)
        }
    }

    static func openSettings() {
        if let url = URL(string: UIApplication.openSettingsURLString) {
            UIApplication.shared.open(url)
        }
    }

    static func openConsole() {
        if let url = URL(string: "http://\(SharedConfig.host):5173") {
            UIApplication.shared.open(url)
        }
    }
}
