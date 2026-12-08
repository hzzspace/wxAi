import SwiftUI
import UIKit
import Foundation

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

    @State private var testResult = ""
    @State private var now = Date()

    private let ticker = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationView {
            Form {
                Section(header: Text("PC 服务")) {
                    TextField("PC IP", text: $host)
                        .keyboardType(.numbersAndPunctuation)
                        .autocapitalization(.none)
                    TextField("端口", value: $port, format: .number)
                        .keyboardType(.numberPad)
                    TextField("Token", text: $token)
                        .autocapitalization(.none)
                    TextField("设备名", text: $deviceName)
                        .autocapitalization(.none)
                    Button("测试 PC 连接") { testPC() }
                    if !testResult.isEmpty {
                        Text(testResult)
                            .font(.footnote)
                            .foregroundColor(.secondary)
                    }
                }

                Section(header: Text("采集参数")) {
                    Stepper("帧率：\(fps) fps", value: $fps, in: 1...15)
                    Picker("最大宽度", selection: $maxWidth) {
                        Text("720").tag(720)
                        Text("1080").tag(1080)
                    }
                    HStack {
                        Text("JPEG 质量")
                        Slider(value: $jpegQuality, in: 0.3...0.9, step: 0.05)
                        Text(String(format: "%.2f", jpegQuality))
                            .monospacedDigit()
                            .frame(width: 44)
                    }
                }

                Section(header: Text("聊天区裁剪（归一化 0~1）")) {
                    HStack {
                        Text("X"); TextField("0", value: $cropX, format: .number)
                        Text("Y"); TextField("0", value: $cropY, format: .number)
                    }
                    HStack {
                        Text("W"); TextField("1", value: $cropW, format: .number)
                        Text("H"); TextField("1", value: $cropH, format: .number)
                    }
                    Text("先用默认值；等 PC 校准页确认后再微调。")
                        .font(.footnote)
                        .foregroundColor(.secondary)
                }

                Section(header: Text("状态")) {
                    HStack {
                        Text("WebSocket")
                        Spacer()
                        Text(wsText)
                            .foregroundColor(wsOK ? .green : .secondary)
                    }
                    HStack {
                        Text("最近一帧")
                        Spacer()
                        Text(frameText)
                            .monospacedDigit()
                    }
                    HStack {
                        Text("分辨率")
                        Spacer()
                        Text(sizeText)
                            .monospacedDigit()
                    }
                    HStack {
                        Text("序号")
                        Spacer()
                        Text(seqText)
                            .monospacedDigit()
                    }
                    if let error = SharedConfig.status("lastError") as? String, !error.isEmpty {
                        Text("错误：\(error)")
                            .font(.footnote)
                            .foregroundColor(.red)
                    }
                }

                Section(header: Text("使用步骤")) {
                    Text("1. 控制中心 → 屏幕录制 → 选择 wxAi → 开始广播")
                    Text("2. 回到微信「固件群」，保持直播")
                    Text("3. PC 控制台确认画面和 OCR 正常")
                    Text("4. 键盘：设置 → 通用 → 键盘 → 添加 wxAi → 允许完全访问")
                    Text("5. 在微信输入框切换到 wxAi 键盘，PC 回复会自动写入")
                }

                Section {
                    Button("打开 iOS 设置") {
                        if let url = URL(string: UIApplication.openSettingsURLString) {
                            UIApplication.shared.open(url)
                        }
                    }
                    Text("本 App 不录像、不写文件、不请求相册权限。")
                        .font(.footnote)
                        .foregroundColor(.secondary)
                }
            }
            .navigationTitle("wxAi Bridge")
            .onReceive(ticker) { value in
                now = value
            }
        }
    }

    private var wsOK: Bool {
        (SharedConfig.status("ws") as? Bool) ?? false
    }

    private var wsText: String {
        wsOK ? "已连接" : "未连接"
    }

    private var frameText: String {
        guard let ts = SharedConfig.status("frameAt") as? Double else { return "—" }
        let age = max(0, now.timeIntervalSince1970 - ts)
        return String(format: "%.1f 秒前", age)
    }

    private var sizeText: String {
        let w = SharedConfig.status("width") as? Int ?? 0
        let h = SharedConfig.status("height") as? Int ?? 0
        return w > 0 ? "\(w)×\(h)" : "—"
    }

    private var seqText: String {
        let value = SharedConfig.status("seq") as? Int ?? 0
        return "\(value)"
    }

    private func testPC() {
        guard let url = SharedConfig.statusURL else { return }
        testResult = "测试中…"
        URLSession.shared.dataTask(with: url) { data, response, error in
            DispatchQueue.main.async {
                if let error {
                    testResult = "连接失败：\(error.localizedDescription)"
                } else if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                    testResult = "PC 在线"
                } else {
                    testResult = "PC 返回异常"
                }
            }
        }.resume()
    }
}
