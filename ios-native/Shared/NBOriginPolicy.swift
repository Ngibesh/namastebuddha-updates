import Foundation

public enum DiscoverySource: String, Sendable {
    case bundled
    case bootstrap
    case lanDiscovery
    case previouslyConfirmed
    case deepLink
}

public enum OriginDecision: Equatable, Sendable {
    case allowed
    case requiresLANConfirmation
    case rejected
}

public struct ServerOrigin: Equatable, Sendable {
    public let normalized: String
    public let scheme: String
    public let host: String
    public let port: Int?

    public init?(_ raw: String) {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 2048,
              var components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let decodedHost = components.host, !decodedHost.isEmpty,
              components.username == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              components.path.isEmpty || components.path == "/",
              components.port == nil || (1...65535).contains(components.port!) else { return nil }
        let host = decodedHost.lowercased().hasSuffix(".") ? String(decodedHost.lowercased().dropLast()) : decodedHost.lowercased()
        guard !host.isEmpty, !ServerOrigin.isFileShareHost(host), !host.contains("%") else { return nil }
        if host.contains(":"), !host.hasPrefix("[") {
            components.host = "[\(host)]"
        } else {
            components.host = host
        }
        components.path = ""
        guard let normalized = components.url?.absoluteString else { return nil }
        self.normalized = normalized
        self.scheme = scheme
        self.host = host
        self.port = components.port
    }

    private static func isFileShareHost(_ host: String) -> Bool {
        let blocked = ["1drv.ms", "1drv.com", "onedrive.live.com", "onedrive.com",
                       "sharepoint.com", "storage.live.com", "drive.google.com", "dropbox.com",
                       "dropboxusercontent.com", "box.com", "mega.nz", "mediafire.com", "wetransfer.com"]
        return blocked.contains { host == $0 || host.hasSuffix("." + $0) }
    }

    public var isPrivateLANHost: Bool {
        if host == "localhost" || host.hasSuffix(".local") { return true }
        let unbracketed = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        if unbracketed.hasPrefix("fc") || unbracketed.hasPrefix("fd") || unbracketed.hasPrefix("fe80") { return true }
        if unbracketed == "::1" { return true }
        let octets = unbracketed.split(separator: ".").compactMap { Int($0) }
        guard octets.count == 4, octets.allSatisfy({ 0...255 ~= $0 }) else { return false }
        if octets[0] == 10 || octets[0] == 127 { return true }
        if octets[0] == 172 && (16...31).contains(octets[1]) { return true }
        if octets[0] == 192 && octets[1] == 168 { return true }
        if octets[0] == 169 && octets[1] == 254 { return true }
        return false
    }

    public var allowsCleartextByDefault: Bool { false }
}

public struct OriginPolicy: Sendable {
    public let confirmedLANOrigins: Set<String>

    public init(confirmedLANOrigins: Set<String> = []) {
        self.confirmedLANOrigins = confirmedLANOrigins
    }

    public func evaluate(_ raw: String, source: DiscoverySource) -> OriginDecision {
        guard let origin = ServerOrigin(raw) else { return .rejected }
        if origin.scheme == "https" { return .allowed }
        guard origin.isPrivateLANHost else { return .rejected }
        if confirmedLANOrigins.contains(origin.normalized) { return .allowed }
        return source == .lanDiscovery ? .requiresLANConfirmation : .rejected
    }

    public func permits(_ raw: String) -> Bool { evaluate(raw, source: .previouslyConfirmed) == .allowed }
}

public struct ReceiptLinkValidator: Sendable {
    private let allowedERPOrigin: String
    private let originPolicy: OriginPolicy

    public init(allowedERPOrigin: String, confirmedLANOrigins: Set<String> = []) {
        self.allowedERPOrigin = allowedERPOrigin
        self.originPolicy = OriginPolicy(confirmedLANOrigins: confirmedLANOrigins)
    }

    /// Only same-ERP receipt links are accepted. Admission, invoice, update, and arbitrary web URLs are rejected.
    public func validate(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 4096,
              let url = URL(string: trimmed), ["http", "https"].contains(url.scheme?.lowercased() ?? ""),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.username == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              let origin = ServerOrigin(components.scheme.map { "\($0)://\(components.host ?? "")\(components.port.map { ":\($0)" } ?? "")" }),
              origin.normalized == ServerOrigin(allowedERPOrigin)?.normalized,
              originPolicy.permits(origin.normalized) else { return nil }
        let parts = components.path.split(separator: "/").map(String.init)
        guard parts.count >= 2, parts[0] == "receipts", isReceiptToken(parts[1]) else { return nil }
        if parts.count > 2 {
            let suffixes = ["image.png", "download.jpg", "view.pdf", "download.pdf", "qr.png", "admission"]
            guard parts.count == 3, suffixes.contains(parts[2]) else { return nil }
        }
        return url
    }

    public func validateDeepLink(_ url: URL) -> URL? {
        guard url.scheme?.lowercased() == "namastebuddha", url.host?.lowercased() == "receipt",
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.fragment == nil, components.queryItems?.count == 1,
              let item = components.queryItems?.first, item.name == "url",
              let value = item.value else { return nil }
        return validate(value)
    }

    private func isReceiptToken(_ token: String) -> Bool {
        guard (16...128).contains(token.count) else { return false }
        return token.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_" }
    }
}

public struct AdmissionLinkValidator: Sendable {
    private let allowedERPOrigin: String
    private let originPolicy: OriginPolicy

    public init(allowedERPOrigin: String, confirmedLANOrigins: Set<String> = []) {
        self.allowedERPOrigin = allowedERPOrigin
        self.originPolicy = OriginPolicy(confirmedLANOrigins: confirmedLANOrigins)
    }

    public func validate(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 4096,
              let url = URL(string: trimmed), ["http", "https"].contains(url.scheme?.lowercased() ?? ""),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.username == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              let origin = ServerOrigin(components.scheme.map { "\($0)://\(components.host ?? "")\(components.port.map { ":\($0)" } ?? "")" }),
              origin.normalized == ServerOrigin(allowedERPOrigin)?.normalized,
              originPolicy.permits(origin.normalized) else { return nil }
        let parts = components.path.split(separator: "/").map(String.init)
        let directAdmission = parts.count == 2 && parts[0] == "admissions" && isToken(parts[1])
        let receiptAdmission = parts.count == 3 && parts[0] == "receipts" && isToken(parts[1]) && parts[2] == "admission"
        guard directAdmission || receiptAdmission else { return nil }
        return url
    }

    private func isToken(_ token: String) -> Bool {
        guard (16...128).contains(token.count) else { return false }
        return token.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_" }
    }
}

public struct InvoiceLinkValidator: Sendable {
    private let allowedERPOrigin: String
    private let originPolicy: OriginPolicy

    public init(allowedERPOrigin: String, confirmedLANOrigins: Set<String> = []) {
        self.allowedERPOrigin = allowedERPOrigin
        self.originPolicy = OriginPolicy(confirmedLANOrigins: confirmedLANOrigins)
    }

    public func validate(_ raw: String) -> URL? {
        guard raw.count <= 4096, let url = URL(string: raw),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.username == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              let scheme = components.scheme, let host = components.host,
              let origin = ServerOrigin("\(scheme)://\(host)\(components.port.map { ":\($0)" } ?? "")"),
              origin.normalized == ServerOrigin(allowedERPOrigin)?.normalized,
              originPolicy.permits(origin.normalized) else { return nil }
        let parts = components.path.split(separator: "/").map(String.init)
        guard parts.count == 2, parts[0] == "invoices", (16...256).contains(parts[1].count),
              parts[1].unicodeScalars.allSatisfy({ CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_" }) else { return nil }
        return url
    }
}

public struct ReceiptRequest: Equatable, Sendable {
    public let url: URL
    public let token: String
    public let download: Bool

    public init?(raw: String, allowedERPOrigin: String, confirmedLANOrigins: Set<String> = []) {
        guard let url = ReceiptLinkValidator(allowedERPOrigin: allowedERPOrigin,
                                              confirmedLANOrigins: confirmedLANOrigins).validate(raw),
              let token = URLComponents(url: url, resolvingAgainstBaseURL: false)?.path.split(separator: "/").dropFirst().first else { return nil }
        self.url = url
        self.token = String(token)
        self.download = url.path.hasSuffix("download.pdf")
    }
}
