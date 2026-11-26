import Foundation
import SwiftUI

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
                                           user: response.user, savedAt: Date())
            try keychain.write(snapshot)
            session = snapshot
            try await database.activate(fence: snapshot.fence, now: Date())
            message = ""
            return true
        } catch {
            message = error.localizedDescription
            session = nil
            try? keychain.clear()
            return false
        }
    }

    public func validate() async {
        do {
            _ = try await refreshIdentity()
        } catch APIError.http(let status, _) where status == 401 {
            await signOutLocal()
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
                                      user: response.user, savedAt: Date())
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
                                          user: user, savedAt: Date())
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
