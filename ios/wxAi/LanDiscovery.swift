import Foundation
import Darwin

/// 局域网自动发现 PC：
/// 1. 取手机 Wi-Fi 的 IPv4 地址，推出 /24 网段；
/// 2. 并发探测 `http://x.x.x.N:8000/api/v1/health`；
/// 3. 第一个返回 {"status":"ok"} 的就是 wxAi PC。
///
/// 不用 UDP 广播：iOS 的广播/多播需要额外 entitlement，免费签名经常没有。
enum LanDiscovery {
    static func find(apiPort: Int = 8000, timeout: TimeInterval = 0.45,
                     completion: @escaping (String?, Int?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            var hosts: [String] = []
            if let local = wifiAddress(), let prefix = subnetPrefix(local) {
                hosts += (1...254).map { "\(prefix).\($0)" }
            }
            // iPhone USB 个人热点：手机 172.20.10.1，PC 通常 172.20.10.2
            hosts += (2...14).map { "172.20.10.\($0)" }
            var seen = Set<String>()
            hosts = hosts.filter { seen.insert($0).inserted }
            guard !hosts.isEmpty else {
                completion(nil, nil)
                return
            }

            let config = URLSessionConfiguration.ephemeral
            config.timeoutIntervalForRequest = timeout
            config.timeoutIntervalForResource = timeout + 0.3
            config.waitsForConnectivity = false
            let session = URLSession(configuration: config)

            let queue = OperationQueue()
            queue.maxConcurrentOperationCount = 48
            queue.qualityOfService = .userInitiated
            let lock = NSLock()
            var hit: (String, Int)?

            for host in hosts {
                queue.addOperation {
                    lock.lock()
                    let done = hit != nil
                    lock.unlock()
                    if done { return }
                    guard let port = probe(host: host, port: apiPort, session: session, timeout: timeout) else {
                        return
                    }
                    lock.lock()
                    if hit == nil { hit = (host, port) }
                    lock.unlock()
                }
            }
            queue.waitUntilAllOperationsAreFinished()
            session.invalidateAndCancel()
            completion(hit?.0, hit?.1)
        }
    }

    private static func probe(host: String, port: Int, session: URLSession, timeout: TimeInterval) -> Int? {
        guard let url = URL(string: "http://\(host):\(port)/api/v1/health") else { return nil }
        var req = URLRequest(url: url)
        req.timeoutInterval = timeout
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        session.dataTask(with: req) { data, resp, err in
            defer { sem.signal() }
            guard err == nil,
                  (resp as? HTTPURLResponse)?.statusCode == 200,
                  let data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let d = obj["data"] as? [String: Any],
                  (d["status"] as? String) == "ok" else { return }
            ok = true
        }.resume()
        _ = sem.wait(timeout: .now() + timeout + 0.2)
        return ok ? port : nil
    }

    /// 手机 Wi-Fi 的 IPv4
    static func wifiAddress() -> String? {
        var address: String?
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return nil }
        defer { freeifaddrs(ifaddr) }
        var ptr = first
        while true {
            let interface = ptr.pointee
            if let addr = interface.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET) {
                let name = String(cString: interface.ifa_name)
                if name == "en0" {
                    var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
                    let len = socklen_t(addr.pointee.sa_len)
                    if getnameinfo(addr, len, &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0 {
                        address = String(cString: host)
                    }
                }
            }
            guard let next = interface.ifa_next else { break }
            ptr = next
        }
        return address
    }

    private static func subnetPrefix(_ ip: String) -> String? {
        let parts = ip.split(separator: ".")
        guard parts.count == 4 else { return nil }
        return parts.dropLast().joined(separator: ".")
    }
}
