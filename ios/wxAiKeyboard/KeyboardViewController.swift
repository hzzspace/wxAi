import UIKit

/// 极简键盘扩展：只负责把 PC 发来的文本 insertText 到当前输入框。
/// 不做联想、不落盘、不请求相册。
final class KeyboardViewController: UIInputViewController {
    private let statusLabel = UILabel()
    private var ws: WSClient?
    private var connected = false

    override func viewDidLoad() {
        super.viewDidLoad()
        SharedConfig.registerDefaults()
        setupUI()
        connect()
    }

    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        updateAccessHint()
        if !connected { connect() }
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        ws?.disconnect()
        ws = nil
        connected = false
    }

    private func setupUI() {
        view.backgroundColor = UIColor.systemBackground

        let title = UILabel()
        title.text = "wxAi 键盘"
        title.font = .systemFont(ofSize: 15, weight: .semibold)

        statusLabel.text = "未连接"
        statusLabel.font = .systemFont(ofSize: 12)
        statusLabel.textColor = .secondaryLabel

        let systemButton = UIButton(type: .system)
        systemButton.setTitle("系统键盘", for: .normal)
        systemButton.addTarget(self, action: #selector(nextKeyboard), for: .touchUpInside)

        let retryButton = UIButton(type: .system)
        retryButton.setTitle("重连", for: .normal)
        retryButton.addTarget(self, action: #selector(reconnect), for: .touchUpInside)

        let buttons = UIStackView(arrangedSubviews: [systemButton, retryButton])
        buttons.axis = .horizontal
        buttons.spacing = 16
        buttons.distribution = .equalSpacing

        let stack = UIStackView(arrangedSubviews: [title, statusLabel, buttons])
        stack.axis = .vertical
        stack.spacing = 10
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)

        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -16),
            stack.topAnchor.constraint(equalTo: view.topAnchor, constant: 14),
        ])

        let height = view.heightAnchor.constraint(equalToConstant: 170)
        height.priority = .defaultHigh
        height.isActive = true
    }

    private func updateAccessHint() {
        if !hasFullAccess {
            statusLabel.text = "需要完全访问：设置 → 通用 → 键盘 → wxAi → 允许完全访问"
            statusLabel.textColor = .systemOrange
        }
    }

    @objc private func nextKeyboard() {
        advanceToNextInputMode()
    }

    @objc private func reconnect() {
        ws?.disconnect()
        ws = nil
        connected = false
        connect()
    }

    private func connect() {
        guard hasFullAccess else {
            updateAccessHint()
            return
        }
        guard let url = SharedConfig.keyboardURL else { return }
        statusLabel.text = "连接中…"
        statusLabel.textColor = .secondaryLabel

        let client = WSClient(url: url)
        client.onState = { [weak self] ok in
            DispatchQueue.main.async {
                self?.connected = ok
                self?.statusLabel.text = ok ? "已连接 · 等待 PC 文本" : "未连接"
                self?.statusLabel.textColor = ok ? .systemGreen : .secondaryLabel
            }
        }
        client.onError = { [weak self] message in
            DispatchQueue.main.async {
                self?.statusLabel.text = "错误：\(message)"
                self?.statusLabel.textColor = .systemRed
            }
        }
        client.onText = { [weak self] text in
            self?.handle(text)
        }
        ws = client
        client.connect()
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
            case "send":
                self.textDocumentProxy.insertText("\n")
            case "delete":
                self.textDocumentProxy.deleteBackward()
            default:
                break
            }
        }
    }
}
