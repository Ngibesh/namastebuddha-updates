import Darwin
import Foundation

public enum LANDISDiscovery {
    public static let magic = Data("NAMASTE_BUDDHA_DISCOVER_V1".utf8)
    public static let service = "namaste-buddha"

    public static func discover(timeout: TimeInterval = 2.2) async -> [String] {
        await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                continuation.resume(returning: discoverSynchronously(timeout: timeout))
            }
        }
    }

    private static func discoverSynchronously(timeout: TimeInterval) -> [String] {
        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { return [] }
        defer { close(fd) }
        var reuse: Int32 = 1
        var broadcast: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))
        setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &broadcast, socklen_t(MemoryLayout<Int32>.size))
        let payload = Array(magic)
        for target in ["255.255.255.255", "127.0.0.1"] {
            var address = sockaddr_in()
            address.sin_family = sa_family_t(AF_INET)
            address.sin_port = in_port_t(8788).bigEndian
            address.sin_addr.s_addr = inet_addr(target)
            _ = payload.withUnsafeBytes { requestPointer in
                withUnsafeBytes(of: &address) { addressPointer in
                    sendto(fd, requestPointer.baseAddress, payload.count, 0,
                           addressPointer.bindMemory(to: sockaddr.self), socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
        var values: [String] = []
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            var readSet = fd_set()
            FD_SET(fd, &readSet)
            var wait = timeval(tv_sec: 0, tv_usec: 200_000)
            guard select(fd + 1, &readSet, nil, nil, &wait) > 0 else { continue }
            var buffer = [UInt8](repeating: 0, count: 4096)
            var source = sockaddr_in()
            var sourceLength = socklen_t(MemoryLayout<sockaddr_in>.size)
            let count = buffer.withUnsafeMutableBytes { pointer in
                recvfrom(fd, pointer.baseAddress, pointer.count, 0, &source, &sourceLength)
            }
            guard count > 0, let object = try? JSONValue.decodeData(Data(buffer.prefix(count))),
                  object["service"]?.stringValue == service,
                  let candidates = object["urls"]?.arrayValue?.compactMap(\.stringValue) else { continue }
            for candidate in candidates {
                let decision = OriginPolicy().evaluate(candidate, source: .lanDiscovery)
                if decision != .rejected && !values.contains(candidate) { values.append(candidate) }
            }
        }
        return values
    }
}
