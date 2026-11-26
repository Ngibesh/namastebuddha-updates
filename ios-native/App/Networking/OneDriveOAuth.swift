import Foundation

public struct OneDriveIdentity: Codable, Equatable, Sendable {
    public let email: String
    public let displayName: String
    public let subject: String

    public init(email: String, displayName: String, subject: String) {
        self.email = email
        self.displayName = displayName
        self.subject = subject
    }
}

public struct OneDriveConnectionState: Sendable {
    public let clientID: String?
    public let identity: OneDriveIdentity?
    public let hasRefreshToken: Bool
}

private struct OneDriveOAuthToken: Codable, Sendable {
    var clientID: String
    var accessToken: String
    var refreshToken: String?
    var expiresAt: Date
    var scope: String
    var identity: OneDriveIdentity?
}

/// Public-client device-code OAuth with immediate persistence of rotated refresh tokens.
/// Tokens live only in the identity-scoped, device-only Keychain record.
public actor OneDriveTokenManager {
    public static let shared = OneDriveTokenManager()
    public static let scopes = "User.Read Files.ReadWrite offline_access"
    private static let refreshSkew: TimeInterval = 120
    private static let maximumOAuthBytes = 64 * 1024
    private static let maximumFormBytes = 128 * 1024

    private let keychain = OneDriveKeychainStore.shared
    private let http = RelayHTTPClient.shared
    private var refreshTasks: [String: Task<String, Error>] = [:]

    private init() {}

    public func connectionState(fence: IdentityFence) -> OneDriveConnectionState {
        guard let token = try? keychain.read("onedrive-oauth-v1", fence: fence),
              let record = try? JSONDecoder().decode(OneDriveOAuthToken.self, from: token) else {
            return OneDriveConnectionState(clientID: nil, identity: nil, hasRefreshToken: false)
        }
        return OneDriveConnectionState(clientID: record.clientID, identity: record.identity,
                                       hasRefreshToken: record.refreshToken?.isEmpty == false)
    }

    public func authorize(clientID: String, fence: IdentityFence,
                          onChallenge: @escaping @Sendable (String, String) async -> Void) async throws {
        let clientID = try validatedClientID(clientID)
        let challengeValue = try await postForm(endpoint: "devicecode", fields: ["client_id": clientID, "scope": Self.scopes])
        let object = try RelayValidation.object(challengeValue, name: "device-code challenge", maxBytes: Self.maximumOAuthBytes)
        let deviceCode = try requiredToken(object["device_code"], maximum: 4096, name: "device_code")
        let verificationURI = try RelayValidation.string(object["verification_uri"], "verification_uri")
        _ = try RelayURLPolicy.validate(verificationURI, kind: .verification)
        let userCode = try requiredToken(object["user_code"], maximum: 64, name: "user_code")
        var interval = try boundedInteger(object["interval"], name: "interval", default: 5, minimum: 1, maximum: 60)
        let lifetime = try boundedInteger(object["expires_in"], name: "expires_in", default: 900, minimum: 1, maximum: 1800)
        await onChallenge(verificationURI, userCode)
        let deadline = Date().addingTimeInterval(TimeInterval(lifetime))
        while Date() < deadline {
            try Task.checkCancellation()
            let delay = min(Double(interval), max(0, deadline.timeIntervalSinceNow))
            try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
            try Task.checkCancellation()
            let fields = [
                "client_id": clientID,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": deviceCode,
            ]
            let value = try await postForm(endpoint: "token", fields: fields, allowedStatuses: [400])
            let response = try RelayValidation.object(value, name: "token response", maxBytes: Self.maximumOAuthBytes)
            if let error = response["error"]?.stringValue {
                switch error {
                case "authorization_pending": continue
                case "slow_down": interval = min(interval + 5, 30); continue
                case "expired_token", "authorization_declined", "access_denied":
                    throw RelayError.authentication("Microsoft device-code authorization was not completed", code: error)
                default:
                    throw oauthFailure(status: 400)
                }
            }
            let token = try parseToken(response, clientID: clientID, previousRefreshToken: nil, requireRefresh: true)
            try persist(token, fence: fence)
            return
        }
        throw RelayError.authentication("Microsoft device-code authorization timed out", code: "expired_token")
    }

    public func accessToken(fence: IdentityFence) async throws -> String {
        guard let token = try keychain.read("onedrive-oauth-v1", fence: fence),
              let record = try? JSONDecoder().decode(OneDriveOAuthToken.self, from: token) else {
            throw RelayError.authentication("OneDrive is not connected", code: "reauthorization_required")
        }
        if !record.accessToken.isEmpty, record.expiresAt.timeIntervalSinceNow > Self.refreshSkew {
            return record.accessToken
        }
        let account = RelayIdentityScope.account(fence.encoded, purpose: "onedrive-oauth-v1")
        if let existing = refreshTasks[account] { return try await existing.value }
        let task = Task { try await self.refresh(record: record, fence: fence) }
        refreshTasks[account] = task
        defer { refreshTasks[account] = nil }
        return try await task.value
    }

    public func expireAccessToken(fence: IdentityFence) throws {
        guard let data = try keychain.read("onedrive-oauth-v1", fence: fence),
              var record = try? JSONDecoder().decode(OneDriveOAuthToken.self, from: data) else { return }
        record.accessToken = ""
        record.expiresAt = .distantPast
        try keychain.write(JSONEncoder().encode(record), purpose: "onedrive-oauth-v1", fence: fence)
    }

    public func verifiedIdentity(fence: IdentityFence) async throws -> OneDriveIdentity {
        let token = try await accessToken(fence: fence)
        var request = try graphRequest(path: "/v1.0/me", token: token)
        request.httpMethod = "GET"
        var response = try await http.perform(request, kind: .graph, maximumBytes: Self.maximumOAuthBytes)
        if response.status == 401 {
            try expireAccessToken(fence: fence)
            let refreshed = try await accessToken(fence: fence)
            request = try graphRequest(path: "/v1.0/me", token: refreshed)
            request.httpMethod = "GET"
            response = try await http.perform(request, kind: .graph, maximumBytes: Self.maximumOAuthBytes)
        }
        try requireSuccess(response, operation: "identity")
        let value = try RelayJSON.parse(response.data, maxBytes: Self.maximumOAuthBytes)
        let object = try RelayValidation.object(value, name: "Graph identity", maxBytes: Self.maximumOAuthBytes)
        let email = (object["mail"]?.stringValue ?? object["userPrincipalName"]?.stringValue ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !email.isEmpty, email.utf8.count <= 254, !email.unicodeScalars.contains(where: { $0.value < 32 }) else {
            throw RelayError.validation("Graph did not return a valid account identity", code: "invalid_response")
        }
        let identity = OneDriveIdentity(
            email: email,
            displayName: String((object["displayName"]?.stringValue ?? "").prefix(256)),
            subject: String((object["id"]?.stringValue ?? "").prefix(128))
        )
        guard let data = try keychain.read("onedrive-oauth-v1", fence: fence),
              var record = try? JSONDecoder().decode(OneDriveOAuthToken.self, from: data) else {
            throw RelayError.authentication("OneDrive token storage changed during verification", code: "reauthorization_required")
        }
        record.identity = identity
        try keychain.write(JSONEncoder().encode(record), purpose: "onedrive-oauth-v1", fence: fence)
        return identity
    }

    public func disconnect(fence: IdentityFence) throws {
        try keychain.delete("onedrive-oauth-v1", fence: fence)
        let account = RelayIdentityScope.account(fence.encoded, purpose: "onedrive-oauth-v1")
        refreshTasks[account]?.cancel()
        refreshTasks[account] = nil
    }

    private func refresh(record: OneDriveOAuthToken, fence: IdentityFence) async throws -> String {
        guard let refreshToken = record.refreshToken, !refreshToken.isEmpty else {
            throw RelayError.authentication("OneDrive refresh token is missing", code: "reauthorization_required")
        }
        _ = try validatedClientID(record.clientID)
        let value = try await postForm(endpoint: "token", fields: [
            "client_id": record.clientID,
            "grant_type": "refresh_token",
            "refresh_token": refreshToken,
            "scope": Self.scopes,
        ], allowedStatuses: [400])
        let object = try RelayValidation.object(value, name: "refresh response", maxBytes: Self.maximumOAuthBytes)
        if object["error"]?.stringValue == "invalid_grant" || object["error"]?.stringValue == "interaction_required" {
            throw RelayError.authentication("OneDrive authorization must be renewed", code: "reauthorization_required")
        }
        guard object["error"] == nil else { throw oauthFailure(status: 400) }
        var refreshed = try parseToken(object, clientID: record.clientID,
                                       previousRefreshToken: refreshToken, requireRefresh: false)
        refreshed.identity = record.identity
        // Persist before returning so a process stop cannot lose Microsoft's rotated token.
        try persist(refreshed, fence: fence)
        return refreshed.accessToken
    }

    private func parseToken(_ object: [String: RelayJSON], clientID: String,
                            previousRefreshToken: String?, requireRefresh: Bool) throws -> OneDriveOAuthToken {
        let accessToken = try requiredToken(object["access_token"], maximum: 65_536, name: "access_token")
        let refreshToken: String?
        if let raw = object["refresh_token"], raw != .null {
            refreshToken = try requiredToken(raw, maximum: 65_536, name: "refresh_token")
        } else { refreshToken = previousRefreshToken }
        if requireRefresh || refreshToken == nil {
            guard let refreshToken, !refreshToken.isEmpty else {
                throw RelayError.authentication("Microsoft did not return a refresh token", code: "reauthorization_required")
            }
        }
        let seconds = try boundedInteger(object["expires_in"], name: "expires_in", default: 3600, minimum: 1, maximum: 86_400)
        let scope = object["scope"]?.stringValue ?? Self.scopes
        let granted = Set(scope.split(separator: " ").map(String.init))
        guard Set(["User.Read", "Files.ReadWrite", "offline_access"]).isSubset(of: granted) else {
            throw RelayError.authorization("Microsoft did not grant the required OneDrive scopes", code: "permission_denied")
        }
        return OneDriveOAuthToken(clientID: clientID, accessToken: accessToken, refreshToken: refreshToken,
                                  expiresAt: Date().addingTimeInterval(TimeInterval(seconds)), scope: scope, identity: nil)
    }

    private func postForm(endpoint: String, fields: [String: String],
                          allowedStatuses: [Int] = []) async throws -> RelayJSON {
        let body = formData(fields)
        guard body.count <= Self.maximumFormBytes else {
            throw RelayError.validation("OAuth form exceeds the byte limit", code: "size_limit")
        }
        var request = URLRequest(url: try RelayURLPolicy.oauthURL(endpoint), cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.httpMethod = "POST"
        request.httpBody = body
        request.timeoutInterval = 30
        request.setValue("application/x-www-form-urlencoded; charset=UTF-8", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let response = try await http.perform(request, kind: .oauth, maximumBytes: Self.maximumOAuthBytes)
        guard (200..<300).contains(response.status) else {
            guard allowedStatuses.contains(response.status), !response.data.isEmpty,
                  let value = try? RelayJSON.parse(response.data, maxBytes: Self.maximumOAuthBytes),
                  let object = try? RelayValidation.object(value, name: "OAuth error", maxBytes: Self.maximumOAuthBytes) else {
                throw oauthFailure(status: response.status)
            }
            if object["error"]?.stringValue == "invalid_grant" {
                throw RelayError.authentication("OneDrive authorization must be renewed", code: "reauthorization_required")
            }
            return .object(object)
        }
        return try RelayJSON.parse(response.data, maxBytes: Self.maximumOAuthBytes)
    }

    private func persist(_ token: OneDriveOAuthToken, fence: IdentityFence) throws {
        try keychain.write(JSONEncoder().encode(token), purpose: "onedrive-oauth-v1", fence: fence)
    }

    private func graphRequest(path: String, token: String) throws -> URLRequest {
        _ = try requiredToken(token, maximum: 65_536, name: "access_token")
        let url = try RelayURLPolicy.validate(RelayURLPolicy.graphBase + path, kind: .graph)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return request
    }

    private func requireSuccess(_ response: RelayHTTPResponse, operation: String) throws {
        guard (200..<300).contains(response.status) else { throw graphFailure(response.status) }
        guard !response.data.isEmpty else {
            throw RelayError.validation("OneDrive returned an empty \(operation) response", code: "invalid_response")
        }
    }

    private func oauthFailure(status: Int) -> RelayError {
        RelayError.authentication("Microsoft OAuth request failed with HTTP \(status)", code: "oauth_error")
    }

    private func graphFailure(_ status: Int) -> RelayError {
        let code: String
        switch status {
        case 401, 403: code = "unauthorized"
        case 404: code = "not_found"
        case 409, 412: code = "conflict"
        case 429: code = "rate_limited"
        default: code = status >= 500 ? "server_error" : "http_error"
        }
        return RelayError.validation("OneDrive Graph request failed with HTTP \(status)", code: code)
    }

    private func requiredToken(_ value: RelayJSON?, maximum: Int, name: String) throws -> String {
        guard case .string(let text) = value, !text.isEmpty, text.utf8.count <= maximum,
              text.utf8.allSatisfy({ (33...126).contains($0) }) else {
            throw RelayError.authentication("\(name) is invalid", code: "invalid_response")
        }
        return text
    }

    private func boundedInteger(_ value: RelayJSON?, name: String, default: Int,
                                minimum: Int, maximum: Int) throws -> Int {
        guard let value else { return `default` }
        guard case .integer(let token) = value, let number = Int(token),
              (minimum...maximum).contains(number) else {
            throw RelayError.validation("\(name) is outside the supported range", code: "invalid_response")
        }
        return number
    }

    private func validatedClientID(_ value: String) throws -> String {
        let normalized = value.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let bytes = Array(normalized.utf8)
        guard bytes.count == 36, [8, 13, 18, 23].allSatisfy({ bytes[$0] == 45 }),
              bytes.enumerated().allSatisfy({ index, byte in
                  if [8, 13, 18, 23].contains(index) { return true }
                  return (48...57).contains(byte) || (97...102).contains(byte)
              }) else {
            throw RelayError.validation("client ID must be a public Microsoft application GUID", code: "invalid_client_id")
        }
        return normalized
    }

    private func formData(_ fields: [String: String]) -> Data {
        fields.sorted { $0.key < $1.key }.map { name, value in
            formEncode(name) + "=" + formEncode(value)
        }.joined(separator: "&").data(using: .utf8) ?? Data()
    }

    private func formEncode(_ value: String) -> String {
        String(value.utf8.map { byte -> String in
            if (48...57).contains(byte) || (65...90).contains(byte) || (97...122).contains(byte)
                || [-45, 46, 95, 126].contains(byte) { return String(UnicodeScalar(byte)) }
            if byte == 32 { return "+" }
            return String(format: "%%%02X", byte)
        }.joined())
    }
}
