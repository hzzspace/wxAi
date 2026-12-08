import Foundation

/// 极简 WebSocket 客户端：连接、发送文本、断线重连。
/// 广播扩展和键盘扩展共用；不落盘。
final class WSClient {
    private let url: URL
    private let queue = DispatchQueue(label: "wxai.ws")
    private var session: URLSession?
    private var task: URLSessionWebSocketTask?
    private var closed = false
    private var retry = 0

    var onState: ((Bool) -> Void)?
    var onText: ((String) -> Void)?
    var onError: ((String) -> Void)?

    init(url: URL) {
        self.url = url
    }

    func connect() {
        queue.async { [weak self] in
            guard let self, !self.closed else { return }
            self.task?.cancel(with: .goingAway, reason: nil)
            let cfg = URLSessionConfiguration.default
            cfg.timeoutIntervalForRequest = 10
            let session = URLSession(configuration: cfg)
            self.session = session
            let task = session.webSocketTask(with: self.url)
            self.task = task
            task.resume()
            self.retry = 0
            self.onState?(true)
            self.receive()
        }
    }

    func send(text: String) {
        queue.async { [weak self] in
            guard let self, let task = self.task else { return }
            task.send(.string(text)) { [weak self] error in
                if let error {
                    self?.onError?(error.localizedDescription)
                    self?.scheduleReconnect()
                }
            }
        }
    }

    func disconnect() {
        queue.async { [weak self] in
            guard let self else { return }
            self.closed = true
            self.task?.cancel(with: .normalClosure, reason: nil)
            self.task = nil
            self.session = nil
            self.onState?(false)
        }
    }

    private func receive() {
        task?.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .success(let message):
                switch message {
                case .string(let text):
                    self.onText?(text)
                case .data(let data):
                    if let text = String(data: data, encoding: .utf8) {
                        self.onText?(text)
                    }
                @unknown default:
                    break
                }
                self.receive()
            case .failure(let error):
                self.onState?(false)
                self.onError?(error.localizedDescription)
                self.scheduleReconnect()
            }
        }
    }

    private func scheduleReconnect() {
        queue.asyncAfter(deadline: .now() + min(10, 2 + Double(retry))) { [weak self] in
            guard let self, !self.closed else { return }
            self.retry += 1
            self.connect()
        }
    }
}
