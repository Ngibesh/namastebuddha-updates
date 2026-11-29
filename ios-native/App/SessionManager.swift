import Foundation
import SwiftUI
import CryptoKit
import Security

/// PBKDF2-HMAC-SHA256 verifier used exclusively to unlock a previously
/// authenticated device when no ERP server is reachable. It cannot authorize a
/// different user, a changed password, or a credential rejected by a server.
private enum NativePasswordVerifier {
    private static let iterations = 120_000
    private static let keyBytes = 32
    private static let saltBytes = 16

    static func create(_ password: String) -> String {
        var salt = [UInt8](repeating: 0, count: saltBytes)
        let status = salt.withUnsafeMutableBytes { SecRandomCopyBytes(kSecRandomDefault, saltBytes, $0.baseAddress!) }
        guard status == errSecSuccess else { return "" }
        let key = derive(password, salt: salt, iterations: iterations)
        return encode(field: "pbkdf2_sha256", iterations, Data(salt), Data(key))
    }

    static func verify(_ encoded: String, _ password: String) -> Bool {
        let parts = encoded.split(separator: "$", omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 4, parts[0] == "pbkdf2_sha256",
              let rounds = Int(parts[1]), rounds >= 10_000, rounds <= 600_000,
              let salt = Data(base64Encoded: parts[2]), !salt.isEmpty,
              let expected = Data(base64Encoded: parts[3]), expected.count == keyBytes else { return false }
        let actual = derive(password, salt: [UInt8](salt), iterations: rounds)
        return constantTimeEqual([UInt8](expected), actual)
    }

    private static func derive(_ password: String, salt: [UInt8], iterations: Int) -> [UInt8] {
        let key = SymmetricKey(data: Data(password.utf8))
        let blocks = (keyBytes + 31) / 32
        var output = [UInt8]()
        output.reserveCapacity(blocks * 32)
        for block in 1...blocks {
            var message = Data(salt)
            var counter = UInt32(block).bigEndian
            withUnsafeBytes(of: &counter) { message.append(contentsOf: $0) }
            var u = [UInt8](hmac(key, message))
            var t = u
            for _ in 1..<iterations {
                u = [UInt8](hmac(key, Data(u)))
                for i in 0..<keyBytes { t[i] ^= u[i] }
            }
            output.append(contentsOf: t)
        }
        return Array(output.prefix(keyBytes))
    }

    private static func hmac(_ key: SymmetricKey, _ message: Data) -> Data {
        Data(HMAC<SHA256>.authenticationCode(for: message, using: key))
    }

    private static func constantTimeEqual(_ lhs: [UInt8], _ rhs: [UInt8]) -> Bool {
        guard lhs.count == rhs.count else { return false }
        var difference: UInt8 = 0
        for i in 0..<lhs.count { difference |= lhs[i] ^ rhs[i] }
        return difference == 0
    }

    private static func encode(field: String, _ iterations: Int, _ salt: Data, _ digest: Data) -> String {
        [field, String(iterations), salt.base64EncodedString(), digest.base64EncodedString()].joined(separator: "$")
    }
}

private struct LoginResponse: Decodable {
    let accessToken: String
    let tokenType: String
    let user: ERPUser
    enum CodingKeys: String, CodingKey {
        case accessToken = "access_token"
        case tokenType = "token_type"
        case user
    }
}

private struct MeResponse: Decodable { let user: ERPUser }

@MainActor
public final class SessionManager: ObservableObject {
    @Published public private(set) var session: SessionSnapshot?
    @Published public private(set) var restoring = true
    @Published public var message = ""
    @Published public private(set) var busy = false

    private let keychain = KeychainSessionStore.shared
    private let database: ERPDatabase
    private let client = SecureAPIClient.shared

    public init(database: ERPDatabase) {
        self.database = database
    }

    public func restore() async {
        defer { restoring = false }
        do {
            guard let saved = try keychain.read() else { return }
            let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
            client.updateConfirmedLANOrigins(confirmed)
            guard OriginPolicy(confirmedLANOrigins: confirmed).permits(saved.origin) else {
                try keychain.clear()
                message = L10n.string("error.session", language: .english)
                return
            }
            session = saved
            try await database.activate(fence: saved.fence, now: Date())
            await validate()
        } catch {
            session = nil
            message = error.localizedDescription
        }
    }

    /// Login with hidden discovery. When no server is reachable, unlock only if
    /// the saved password verifier matches; never show a server field to the user.
    public func signIn(discovery: ServerDiscoveryManager, username: String, password: String) async -> Bool {
        let trimmed = username.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty, !password.isEmpty else {
            message = L10n.string("login.username", language: .english)
            return false
        }
        var selected = discovery.selectedOrigin
        if selected == nil {
            await discovery.discover()
            selected = discovery.selectedOrigin
        }
        guard let selected else { return await unlockOffline(username: trimmed, password: password) }
        return await signIn(origin: selected, username: trimmed, password: password)
    }

    public func signIn(origin: String, username: String, password: String) async -> Bool {
        guard !username.trimmingCharacters(in: .whitespaces).isEmpty, !password.isEmpty,
              let selected = Self.validatedOrigin(origin) else {
            message = L10n.string("login.server_discovery", language: .english)
            return false
        }
        busy = true
        defer { busy = false }
        do {
            let body = try JSONEncoder().encode(["username": username.trimmingCharacters(in: .whitespaces),
                                                 "password": password,
                                                 "device_name": "Namaste Buddha Native iOS"])
            let response: LoginResponse = try await client.json(origin: selected, path: "/api/auth/login",
                                                                method: "POST", body: body)
            guard response.tokenType.lowercased() == "bearer", !response.accessToken.isEmpty else {
                throw APIError.invalidResponse
            }
            let snapshot = SessionSnapshot(token: response.accessToken, origin: selected,
                                           user: response.user, savedAt: Date(),
                                           passwordVerifier: NativePasswordVerifier.create(password))
            try keychain.write(snapshot)
            session = snapshot
            try await database.activate(fence: snapshot.fence, now: Date())
            message = ""
            return true
        } catch APIError.http {
            // A reachable server rejected these credentials. Never unlock offline.
            message = L10n.string("error.session", language: .english)
            return false
        } catch is URLError {
            return await unlockOffline(username: username, password: password)
        } catch APIError.offline {
            return await unlockOffline(username: username, password: password)
        } catch {
            message = error.localizedDescription
            session = nil
            try? keychain.clear()
            return false
        }
    }

    private func unlockOffline(username: String, password: String) async -> Bool {
        do {
            guard let saved = try keychain.read(),
                  saved.user.username.caseInsensitiveCompare(username) == .orderedSame,
                  let verifier = saved.passwordVerifier,
                  NativePasswordVerifier.verify(verifier, password) else {
                message = "Saved details do not match."
                return false
            }
            session = saved
            try await database.activate(fence: saved.fence, now: Date())
            message = ""
            return true
        } catch {
            message = error.localizedDescription
            return false
        }
    }

    public func validate() async {
        do {
            _ = try await refreshIdentity()
        } catch APIError.http(let status, _) where status == 401 {
            // A stale origin must not erase a valid local session. Keep saved
            // data and queued changes usable; only background refresh pauses.
            message = "Saved details need refreshing."
        } catch {
            // Cached identity and snapshots remain usable offline. Never fabricate a successful refresh.
            message = error.localizedDescription
        }
    }

    /// Strict permission refresh for relay authorization. Unlike validate(), failures are
    /// returned so a cached permission set can never authorize a new inbound publication.
    public func refreshIdentity() async throws -> ERPUser {
        guard let current = session else { throw MutationError.emptyIdentityFence }
        let response: MeResponse = try await client.json(origin: current.origin, path: "/api/auth/me",
                                                         token: current.token)
        guard response.user.id == current.user.id, response.user.username == current.user.username else {
            throw APIError.invalidResponse
        }
        let updated = SessionSnapshot(token: current.token, origin: current.origin,
                                      user: response.user, savedAt: Date(),
                                      passwordVerifier: current.passwordVerifier)
        try keychain.write(updated)
        session = updated
        return response.user
    }

    public func changePassword(current: String, new: String, confirmation: String) async -> Bool {
        guard let currentSession = session, new == confirmation, !new.isEmpty, !current.isEmpty else {
            message = L10n.string("validation.password", language: .english)
            return false
        }
        busy = true
        defer { busy = false }
        do {
            let body = try JSONEncoder().encode(["current_password": current, "new_password": new,
                                                 "confirm_password": confirmation])
            let _: JSONValue = try await client.json(origin: currentSession.origin,
                                                     path: "/api/auth/change-password", method: "POST",
                                                     token: currentSession.token, body: body)
            var user = currentSession.user
            user.mustChangePassword = false
            let updated = SessionSnapshot(token: currentSession.token, origin: currentSession.origin,
                                          user: user, savedAt: Date(),
                                          passwordVerifier: NativePasswordVerifier.create(new))
            try keychain.write(updated)
            session = updated
            message = ""
            return true
        } catch {
            message = error.localizedDescription
            return false
        }
    }

    public func signOut(revoke: Bool = true) async {
        if revoke, let current = session {
            _ = try? await client.raw(origin: current.origin, path: "/api/auth/logout",
                                      method: "POST", token: current.token)
        }
        await signOutLocal()
    }

    public func signOutLocal() async {
        try? keychain.clear()
        session = nil
        message = ""
    }
}

extension SessionManager {
    private static func validatedOrigin(_ raw: String) -> String? {
        let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
        guard OriginPolicy(confirmedLANOrigins: confirmed).permits(raw), let origin = ServerOrigin(raw) else { return nil }
        return origin.normalized
    }
}
