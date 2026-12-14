import UIKit

/// wxAi 键盘扩展：外观和手感和系统键盘一致，负责：
/// - 正常手动打字（字母/数字/符号/空格/回车/删除/大小写/切换键盘）
/// - 接收 PC 通过 WebSocket 下发的 insert / send / delete 指令并写入输入框
/// - 顶部极简状态条：连接圆点 + 重连按钮（不显示「wxAi 键盘」标题）
/// 不做联想、不落盘、不请求相册。
final class KeyboardViewController: UIInputViewController {

    // MARK: - 状态

    private enum Mode { case letters, numbers, symbols }

    private var mode: Mode = .letters
    private var shiftOn = false
    private var connected = false

    private var ws: WSClient?
    private var deleteTimer: Timer?
    private var receivedAt: Date?

    // MARK: - 视图

    private let statusDot = UIView()
    private let statusLabel = UILabel()
    private let reconnectButton = UIButton(type: .system)
    private let rowsStack = UIStackView()
    private let container = UIView()

    private let keyHeight: CGFloat = 46
    private let keyGap: CGFloat = 6
    private let rowGap: CGFloat = 9

    // MARK: - 生命周期

    override func viewDidLoad() {
        super.viewDidLoad()
        SharedConfig.registerDefaults()
        setupChrome()
        rebuildKeys()
        updateStatus()
        connect()
    }

    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        updateStatus()
        if !connected { connect() }
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        deleteTimer?.invalidate()
        deleteTimer = nil
        ws?.disconnect()
        ws = nil
        connected = false
    }

    override func textDidChange(_ textInput: UITextInput?) {
        super.textDidChange(textInput)
    }

    // MARK: - Chrome（顶栏 + 键区容器）

    private func setupChrome() {
        view.backgroundColor = UIColor.secondarySystemBackground

        container.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(container)

        // 顶部状态条
        let strip = UIView()
        strip.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(strip)

        statusDot.translatesAutoresizingMaskIntoConstraints = false
        statusDot.layer.cornerRadius = 4
        statusDot.backgroundColor = .systemGray3
        strip.addSubview(statusDot)

        statusLabel.translatesAutoresizingMaskIntoConstraints = false
        statusLabel.font = .systemFont(ofSize: 11, weight: .medium)
        statusLabel.textColor = .secondaryLabel
        statusLabel.text = "未连接"
        statusLabel.adjustsFontSizeToFitWidth = true
        statusLabel.minimumScaleFactor = 0.7
        strip.addSubview(statusLabel)

        reconnectButton.translatesAutoresizingMaskIntoConstraints = false
        reconnectButton.setImage(UIImage(systemName: "arrow.clockwise"), for: .normal)
        reconnectButton.tintColor = .link
        reconnectButton.addTarget(self, action: #selector(reconnect), for: .touchUpInside)
        strip.addSubview(reconnectButton)

        // 键区
        rowsStack.translatesAutoresizingMaskIntoConstraints = false
        rowsStack.axis = .vertical
        rowsStack.spacing = rowGap
        rowsStack.distribution = .fillEqually
        container.addSubview(rowsStack)

        NSLayoutConstraint.activate([
            container.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 3),
            container.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -3),
            container.topAnchor.constraint(equalTo: view.topAnchor),
            container.bottomAnchor.constraint(equalTo: view.bottomAnchor, constant: -3),

            strip.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 8),
            strip.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -8),
            strip.topAnchor.constraint(equalTo: container.topAnchor, constant: 2),
            strip.heightAnchor.constraint(equalToConstant: 24),

            statusDot.leadingAnchor.constraint(equalTo: strip.leadingAnchor, constant: 2),
            statusDot.centerYAnchor.constraint(equalTo: strip.centerYAnchor),
            statusDot.widthAnchor.constraint(equalToConstant: 8),
            statusDot.heightAnchor.constraint(equalToConstant: 8),

            statusLabel.leadingAnchor.constraint(equalTo: statusDot.trailingAnchor, constant: 6),
            statusLabel.centerYAnchor.constraint(equalTo: strip.centerYAnchor),

            reconnectButton.trailingAnchor.constraint(equalTo: strip.trailingAnchor, constant: -2),
            reconnectButton.centerYAnchor.constraint(equalTo: strip.centerYAnchor),
            reconnectButton.widthAnchor.constraint(equalToConstant: 30),
            reconnectButton.heightAnchor.constraint(equalToConstant: 24),

            rowsStack.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 3),
            rowsStack.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -3),
            rowsStack.topAnchor.constraint(equalTo: strip.bottomAnchor, constant: 4),
            rowsStack.bottomAnchor.constraint(equalTo: container.bottomAnchor, constant: -4),
        ])

        let h = view.heightAnchor.constraint(equalToConstant: 258)
        h.priority = .defaultHigh
        h.isActive = true
    }

    // MARK: - 键位

    private func rebuildKeys() {
        rowsStack.arrangedSubviews.forEach { $0.removeFromSuperview() }

        switch mode {
        case .letters:
            addRow(lettersRow1)
            addRow(lettersRow2, inset: true)
            addRow(lettersRow3, inset: false, special: true)
            addRow(bottomRow, special: false)
        case .numbers:
            addRow(["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"])
            addRow(["@", "#", "$", "%", "&", "-", "+", "(", ")"])
            addRow(["#+="] + ["/", "*", "\"", "'", ":", ";", "!", "?"], special: true)
            addRow(bottomRowNumbers)
        case .symbols:
            addRow(["[", "]", "{", "}", "#", "%", "^", "*", "+", "="])
            addRow(["_", "\\", "|", "~", "<", ">", "€", "£", "¥", "•"])
            addRow(["123"] + [".", ",", "?", "!", "'", "\"", "-"], special: true)
            addRow(bottomRowNumbers)
        }
    }

    private var lettersRow1: [String] { ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p"] }
    private var lettersRow2: [String] { ["a", "s", "d", "f", "g", "h", "j", "k", "l"] }
    private var lettersRow3: [String] { ["⇧"] + ["z", "x", "c", "v", "b", "n", "m"] + ["⌫"] }

    private var bottomRow: [String] { ["123", "🌐", "空格", "return"] }
    private var bottomRowNumbers: [String] { ["ABC", "🌐", "空格", "return"] }

    private func addRow(_ keys: [String], inset: Bool = false, special: Bool = false) {
        let row = UIStackView()
        row.axis = .horizontal
        row.spacing = keyGap
        row.distribution = .fillProportionally
        if inset {
            let left = UIView()
            let right = UIView()
            left.widthAnchor.constraint(equalToConstant: 14).isActive = true
            right.widthAnchor.constraint(equalToConstant: 14).isActive = true
            row.addArrangedSubview(left)
            keys.forEach { row.addArrangedSubview(makeKey($0, special: special)) }
            row.addArrangedSubview(right)
        } else {
            keys.forEach { row.addArrangedSubview(makeKey($0, special: special)) }
        }
        row.heightAnchor.constraint(equalToConstant: keyHeight).isActive = true
        rowsStack.addArrangedSubview(row)
    }

    private func makeKey(_ title: String, special: Bool) -> KeyButton {
        let key = KeyButton(type: .system)
        key.keyId = title
        key.setTitle(displayTitle(title), for: .normal)
        key.titleLabel?.font = .systemFont(ofSize: title.count > 1 ? 15 : 20, weight: .regular)
        key.setTitleColor(.label, for: .normal)
        key.backgroundColor = special || isSpecial(title)
            ? UIColor.tertiarySystemBackground
            : UIColor.systemBackground
        key.layer.cornerRadius = 6
        key.layer.shadowColor = UIColor.black.cgColor
        key.layer.shadowOpacity = 0.12
        key.layer.shadowRadius = 0.5
        key.layer.shadowOffset = CGSize(width: 0, height: 1)

        if title == "⇧" {
            key.backgroundColor = shiftOn
                ? UIColor.systemBlue.withAlphaComponent(0.18)
                : UIColor.tertiarySystemBackground
            key.tintColor = shiftOn ? .systemBlue : .label
        }

        if title == "⌫" {
            key.addTarget(self, action: #selector(deleteDown), for: .touchDown)
            key.addTarget(self, action: #selector(deleteUp),
                          for: [.touchUpInside, .touchUpOutside, .touchCancel])
        } else if title == "return" {
            key.addTarget(self, action: #selector(insertReturn), for: .touchUpInside)
        } else {
            key.addTarget(self, action: #selector(tapKey(_:)), for: .touchUpInside)
        }

        // 让空格键更宽
        if title == "空格" {
            key.widthAnchor.constraint(greaterThanOrEqualToConstant: 120).isActive = true
        }
        return key
    }

    private func displayTitle(_ title: String) -> String {
        switch title {
        case "空格": return "空格"
        case "return": return "发送"
        case "🌐": return "🌐"
        case "⌫": return "⌫"
        case "⇧": return "⇧"
        case "123", "ABC", "#+=": return title
        default: return shiftOn && mode == .letters ? title.uppercased() : title
        }
    }

    private func isSpecial(_ title: String) -> Bool {
        ["⇧", "⌫", "123", "ABC", "#+=", "🌐", "空格", "return"].contains(title)
    }

    // MARK: - 按键动作

    @objc private func tapKey(_ sender: KeyButton) {
        guard let id = sender.keyId else { return }
        switch id {
        case "⇧":
            shiftOn.toggle()
            rebuildKeys()
            return
        case "123":
            mode = .numbers
            shiftOn = false
            rebuildKeys()
            return
        case "ABC":
            mode = .letters
            rebuildKeys()
            return
        case "#+=":
            mode = .symbols
            rebuildKeys()
            return
        case "🌐":
            advanceToNextInputMode()
            return
        case "空格":
            textDocumentProxy.insertText(" ")
            return
        default:
            textDocumentProxy.insertText(id)
            if shiftOn && mode == .letters {
                shiftOn = false
                rebuildKeys()
            }
        }
    }

    // return 键：单独动作（避免和 delete 的 touchDown 冲突）
    @objc private func insertReturn() {
        textDocumentProxy.insertText("\n")
    }

    @objc private func deleteDown() {
        // 只有 ⌫ 会走到这里
        guard deleteTimer == nil else { return }
        deleteOnce()
        deleteTimer = Timer.scheduledTimer(withTimeInterval: 0.09, repeats: true) { [weak self] _ in
            self?.deleteOnce()
        }
    }

    @objc private func deleteUp() {
        deleteTimer?.invalidate()
        deleteTimer = nil
    }

    private func deleteOnce() {
        textDocumentProxy.deleteBackward()
    }

    // MARK: - 连接 PC

    private func connect() {
        guard hasFullAccess else {
            statusLabel.text = "需完全访问：设置→键盘→wxAi Keyboard"
            statusDot.backgroundColor = .systemOrange
            return
        }
        guard let url = SharedConfig.keyboardURL else { return }
        statusLabel.text = "连接中…"
        statusDot.backgroundColor = .systemOrange

        let client = WSClient(url: url)
        client.onState = { [weak self] ok in
            DispatchQueue.main.async {
                self?.connected = ok
                self?.updateStatus()
            }
        }
        client.onError = { [weak self] message in
            DispatchQueue.main.async {
                self?.connected = false
                self?.statusLabel.text = "错误：\(message)"
                self?.statusDot.backgroundColor = .systemRed
            }
        }
        client.onText = { [weak self] text in
            self?.handle(text)
        }
        ws = client
        client.connect()
    }

    @objc private func reconnect() {
        ws?.disconnect()
        ws = nil
        connected = false
        updateStatus()
        connect()
    }

    private func updateStatus() {
        if !hasFullAccess {
            statusLabel.text = "需完全访问：设置→键盘→wxAi Keyboard"
            statusDot.backgroundColor = .systemOrange
            return
        }
        if connected {
            statusLabel.text = "PC 已连接"
            statusDot.backgroundColor = .systemGreen
        } else {
            statusLabel.text = "未连接 · 点右侧重连"
            statusDot.backgroundColor = .systemGray3
        }
    }

    private func handle(_ text: String) {
        guard let data = text.data(using: .utf8),
              let command = try? JSONDecoder().decode(KeyboardCommand.self, from: data) else {
            return
        }
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            switch command.type {
            case "insert":
                if let value = command.text { self.textDocumentProxy.insertText(value) }
                self.receivedAt = Date()
                self.flashReceived()
            case "send":
                self.textDocumentProxy.insertText("\n")
            case "delete":
                self.textDocumentProxy.deleteBackward()
            default:
                break
            }
        }
    }

    private func flashReceived() {
        statusDot.backgroundColor = .systemBlue
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
            guard let self else { return }
            self.statusDot.backgroundColor = self.connected ? .systemGreen : .systemGray3
        }
    }
}

/// 携带键值标识的按钮。
final class KeyButton: UIButton {
    var keyId: String?
}
