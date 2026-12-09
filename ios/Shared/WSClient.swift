import Foundation

/// 极简 WebSocket 客户端：连接、发送文本、断线重连。
/// 关键：只在 receive/ping 失败时重连，发送失败不触发重连（避免连接风暴）。
/// 广播扩展和键盘扩展共用；不落盘。
final class WSClient {
    private let url: URL
    private let queue = DispatchQueue(label: "wxai.ws")
    private let session: URLSession
    private var task: URLSessionWebSocketTask?
    private var closed = false
    private var connecting = false
    private var reconnectScheduled = false
    private var retry = 0
    private var pingTimer: DispatchSourceTimer?

    var onState: ((Bool) -> Void)?
    var onText: ((String) -> Void)?
    var onError: ((String) -> Void)?

    init(url: URL) {
        self.url = url
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 10
        self.session = URLSession(configuration: cfg)
    }

    func connect() {
        queue.async { [weak self] in
            guard let self, !self.closed, !self.connecting else { return }
            self.connecting = true
            self.reconnectScheduled = false
            self.stopPing()
            self.task?.cancel(with: .goingAway, reason: nil)
            let task = self.session.webSocketTask(with: self.url)
            self.task = task
            task.resume()
            self.retry = 0
            self.onState?(true)
            self.startPing()
            self.receive()
            self.connecting = false
        }
    }

    func send(text: String) {
        queue.async { [weak self] in
            guard let self, let task = self.task else { return }
            task.send(.string(text)) { [weak self] error in
                if let error {
                    self?.onError?(error.localizedDescription)
                    // 不在这里重连：receive() 会感知断开
                }
            }
        }
    }

    func send(data: Data, completion: (() -> Void)? = nil) {
        queue.async { [weak self] in
            guard let self, let task = self.task else {
                completion?()
                return
            }
            task.send(.data(data)) { [weak self] error in
                if let error {
                    self?.onError?(error.localizedDescription)
                }
                completion?()
            }
        }
    }

    func disconnect() {
        queue.async { [weak self] in
            guard let self else { return }
            self.closed = true
            self.stopPing()
            self.task?.cancel(with: .normalClosure, reason: nil)
            self.task = nil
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
        queue.async { [weak self] in
            guard let self, !self.closed, !self.reconnectScheduled else { return }
            self.reconnectScheduled = true
            self.stopPing()
            self.retry = min(self.retry + 1, 6)
            let delay = min(8.0, Double(self.retry) * 0.8 + 0.5)
            self.queue.asyncAfter(deadline: .now() + delay) { [weak self] in
                guard let self else { return }
                self.reconnectScheduled = false
                self.connect()
            }
        }
    }

    private func startPing() {
        stopPing()
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + 5, repeating: 5)
        t.setEventHandler { [weak self] in
            guard let self, let task = self.task else { return }
            task.sendPing { [weak self] error in
                guard let self, let error else { return }
                self.onError?("ping: \(error.localizedDescription)")
                self.task?.cancel(with: .goingAway, reason: nil)
                self.scheduleReconnect()
            }
        }
        t.resume()
        pingTimer = t
    }

    private func stopPing() {
        pingTimer?.cancel()
        pingTimer = nil
    }

    deinit {
        stopPing()
    }
}
