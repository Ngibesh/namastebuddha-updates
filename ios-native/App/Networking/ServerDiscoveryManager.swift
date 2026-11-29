import Foundation
import SwiftUI

public struct DiscoveredServer: Identifiable, Equatable {
    public let origin: String
    public let source: DiscoverySource
    public let decision: OriginDecision
    public let verified: Bool

    public var id: String { "\(source.rawValue):\(origin)" }
    public var isEncrypted: Bool { ServerOrigin(origin)?.scheme == "https" }
}

@MainActor
public final class ServerDiscoveryManager: ObservableObject {
    @Published public private(set) var servers: [DiscoveredServer] = []
    @Published public private(set) var selectedOrigin: String?
    @Published public private(set) var scanning = false
    @Published public var message = ""
    public private(set) var confirmedLANOrigins: Set<String>

    private let defaults = UserDefaults.standard
    private let client = SecureAPIClient.shared

    public init() {
        confirmedLANOrigins = Set(defaults.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
        selectedOrigin = defaults.string(forKey: "nb.selected-origin")
        client.updateConfirmedLANOrigins(confirmedLANOrigins)
    }

    public func discover() async {
        guard !scanning else { return }
        scanning = true
        message = L10n.string("login.scanning", language: .english)
        defer { scanning = false }
        let feed = await client.discoveryFeed()
        let lan = await LANDISDiscovery.discover()
        var candidates: [(String, DiscoverySource)] = []
        candidates += feed.map { ($0, .bootstrap) }
        candidates += lan.map { ($0, .lanDiscovery) }
        if let selectedOrigin { candidates.append((selectedOrigin, .previouslyConfirmed)) }
        var seen: Set<String> = []
        var normalized: [(String, DiscoverySource)] = []
        for (raw, source) in candidates {
            guard let origin = ServerOrigin(raw) else { continue }
            let policy = OriginPolicy(confirmedLANOrigins: confirmedLANOrigins)
            let decision = policy.evaluate(origin.normalized, source: source)
            guard decision != .rejected, !seen.contains(origin.normalized) else { continue }
            seen.insert(origin.normalized)
            normalized.append((origin.normalized, source))
        }
        var results: [DiscoveredServer] = []
        for (origin, source) in normalized {
            let verified = await client.health(origin: origin)
            guard verified else { continue }
            var decision = OriginPolicy(confirmedLANOrigins: confirmedLANOrigins).evaluate(origin, source: source)
            if decision == .requiresLANConfirmation, source == .lanDiscovery {
                // A verified origin on the current private network is trusted in
                // this controlled deployment; no manual confirmation is shown.
                confirmedLANOrigins.insert(origin)
                defaults.set(confirmedLANOrigins.sorted(), forKey: "nb.confirmed-lan-origins")
                client.updateConfirmedLANOrigins(confirmedLANOrigins)
                decision = .allowed
            }
            results.append(DiscoveredServer(origin: origin, source: source,
                                            decision: decision, verified: true))
        }
        servers = results
        // Prefer a verified origin on the current network over a stale saved one.
        if let currentLAN = results.first(where: { $0.source == .lanDiscovery && $0.decision == .allowed }) {
            select(currentLAN)
        } else if let selected = results.first(where: { $0.origin == selectedOrigin }),
                  selected.decision == .allowed {
            select(selected)
        } else if let secure = results.first(where: { $0.decision == .allowed }) {
            select(secure)
        }
        message = results.isEmpty ? L10n.string("error.offline", language: .english)
            : String(format: "%d %@", results.count, L10n.string("login.verified", language: .english))
    }

    public func select(_ server: DiscoveredServer) {
        guard server.verified, server.decision == .allowed else { return }
        selectedOrigin = server.origin
        defaults.set(server.origin, forKey: "nb.selected-origin")
        message = L10n.string("login.verified", language: .english)
    }

    public func confirmLAN(_ server: DiscoveredServer) {
        guard server.verified, server.decision == .requiresLANConfirmation,
              let origin = ServerOrigin(server.origin), origin.scheme == "http", origin.isPrivateLANHost else { return }
        confirmedLANOrigins.insert(origin.normalized)
        defaults.set(confirmedLANOrigins.sorted(), forKey: "nb.confirmed-lan-origins")
        client.updateConfirmedLANOrigins(confirmedLANOrigins)
        select(DiscoveredServer(origin: origin.normalized, source: .previouslyConfirmed,
                                decision: .allowed, verified: true))
    }

    public func openConnectDeepLink(_ url: URL) async -> Bool {
        guard url.scheme?.lowercased() == "namastebuddha", url.host?.lowercased() == "connect",
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.fragment == nil, components.queryItems?.count == 1,
              let raw = components.queryItems?.first(where: { $0.name == "url" })?.value,
              let origin = ServerOrigin(raw) else { return false }
        let decision = OriginPolicy(confirmedLANOrigins: confirmedLANOrigins).evaluate(origin.normalized, source: .deepLink)
        guard decision == .allowed, await client.health(origin: origin.normalized) else { return false }
        select(DiscoveredServer(origin: origin.normalized, source: .deepLink, decision: .allowed, verified: true))
        return true
    }
}
