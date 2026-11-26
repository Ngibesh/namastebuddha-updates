import Foundation
import SwiftUI

@MainActor
public final class OneDriveRelayController: ObservableObject {
    @Published public private(set) var busy = false
    @Published public private(set) var message = ""
    @Published public private(set) var connection = OneDriveConnectionState(clientID: nil, identity: nil, hasRefreshToken: false)
    @Published public private(set) var enrolled = false
    @Published public private(set) var deviceID = ""
    @Published public private(set) var revision: Int64?
    @Published public var clientID = ""
    @Published public private(set) var challengeURL: String?
    @Published public private(set) var challengeCode: String?

    private let database: ERPDatabase
    private let sessions: SessionManager
    private let keychain = OneDriveKeychainStore.shared
    private let tokens = OneDriveTokenManager.shared
    private let client = SecureAPIClient.shared

    public init(database: ERPDatabase, sessions: SessionManager) {
        self.database = database
        self.sessions = sessions
    }

    public func refreshState() async {
        guard let session = sessions.session else {
            connection = OneDriveConnectionState(clientID: nil, identity: nil, hasRefreshToken: false)
            enrolled = false
            deviceID = ""
            revision = nil
            return
        }
        connection = await tokens.connectionState(fence: session.fence)
        enrolled = (try? keychain.enrollment(session.fence)) != nil
        deviceID = enrolled ? (try? stableDeviceID(session.fence)) ?? "" : ""
        revision = (try? await database.relayCursor(fence: session.fence))?.revision
    }

    public func connect() async {
        guard let session = sessions.session, !connection.hasRefreshToken else { return }
        await perform {
            challengeURL = nil
            challengeCode = nil
            try await tokens.authorize(clientID: clientID, fence: session.fence) { url, code in
                await MainActor.run {
                    challengeURL = url
                    challengeCode = code
                }
            }
            _ = try await tokens.verifiedIdentity(fence: session.fence)
            challengeURL = nil
            challengeCode = nil
            message = "OneDrive connected. This device can now enroll with the signed-in ERP user."
        }
    }

    public func enroll() async {
        guard let session = sessions.session, connection.hasRefreshToken else {
            message = "Connect OneDrive before enrollment."
            return
        }
        await perform {
            let user = try await sessions.refreshIdentity()
            guard user.id == session.user.id else {
                throw RelayError.authorization("ERP identity changed before enrollment", code: "identity_fence_changed")
            }
            guard !(try await database.hasPendingRelayJournals(fence: session.fence)) else {
                throw RelayError.conflict("pending relay journals must finish before upload-key re-enrollment", code: "pending_journals")
            }
            _ = try await tokens.verifiedIdentity(fence: session.fence)
            let previousEnrollment = try? keychain.enrollment(session.fence)
            let device = try stableDeviceID(session.fence)
            let body = try JSONEncoder().encode(["device_id": device])
            let json = try await relayJSON(session: session, path: "/api/relay/devices/self-enroll", body: body)
            let enrollment = try RelayEnrollment.parse(json, expectedDeviceID: device, expectedUserID: String(user.id),
                                                       permissions: try RelayPermissions.envelopePermissions(user),
                                                       now: Int64(Date().timeIntervalSince1970))
            try await RelayCredentialLock.shared.withLock {
                guard (try? keychain.enrollment(session.fence)) == previousEnrollment else {
                    throw RelayError.integrity("relay enrollment changed during credential update", code: "relay_state_unavailable")
                }
                guard !(try await database.hasPendingRelayJournals(fence: session.fence)) else {
                    throw RelayError.conflict("pending relay journals must finish before upload-key re-enrollment", code: "pending_journals")
                }
                try keychain.write(enrollment, fence: session.fence)
            }
            enrolled = true
            deviceID = device
            message = "Device enrolled with separate upload and ACK verification keys."
        }
    }

    public func rotateACKKey() async {
        guard let session = sessions.session, session.user.isAdmin,
              let enrollment = try? keychain.enrollment(session.fence) else { return }
        await perform {
            let user = try await sessions.refreshIdentity()
            guard user.isAdmin else { throw RelayError.authorization("administrator permission is required", code: "permission_denied") }
            let path = "/api/relay/devices/\(enrollment.deviceID)/ack-keys/rotate?expires_in_seconds=7776000"
            let json = try await relayJSON(session: session, path: path, body: Data("{}".utf8))
            let rotated = try enrollment.applyingACKRotation(json, now: Int64(Date().timeIntervalSince1970))
            try await RelayCredentialLock.shared.withLock {
                guard (try? keychain.enrollment(session.fence)) == enrollment else {
                    throw RelayError.integrity("relay enrollment changed during credential update", code: "relay_state_unavailable")
                }
                try keychain.write(rotated, fence: session.fence)
            }
            message = "ACK verification key rotated. The next sync will verify a fresh baseline."
        }
    }

    public func disconnect() async {
        guard let session = sessions.session else { return }
        await perform {
            try await RelayCredentialLock.shared.withLock {
                guard !(try await database.hasPendingRelayJournals(fence: session.fence)) else {
                    throw RelayError.conflict("finish pending relay journals before disconnecting", code: "pending_journals")
                }
                try keychain.delete("relay-enrollment-v1", fence: session.fence)
                try await tokens.disconnect(fence: session.fence)
            }
            enrolled = false
            deviceID = ""
            message = "OneDrive sync disconnected. Verified offline snapshots remain available."
        }
    }

    public func syncNow() async {
        guard let session = sessions.session, enrolled, connection.hasRefreshToken else { return }
        await perform {
            let user = try await sessions.refreshIdentity()
            guard sessions.session?.fence == session.fence else {
                throw RelayError.integrity("identity changed before sync", code: "identity_fence_changed")
            }
            let files = GraphRelayTransport(fence: session.fence)
            let result = try await RelayInboundSynchronizer(database: database, files: files).sync(session: session, user: user)
            revision = (try? await database.relayCursor(fence: session.fence))?.revision
            if result.rebaselineRequired {
                message = "A verified replacement baseline is required; the previous offline snapshot was preserved."
            } else if let baseline = result.baselineRevision {
                message = "Verified baseline \(baseline) applied; \(result.appliedDeltas) ordered delta(s) synchronized."
            } else {
                message = "Synchronized \(result.appliedDeltas) ordered delta(s)."
            }
            NotificationCenter.default.post(name: .erpRelayDataChanged, object: nil)
        }
    }

    private func perform(_ work: @escaping () async throws -> Void) async {
        guard !busy else { return }
        busy = true
        message = ""
        defer { busy = false }
        do { try await work() }
        catch { message = error.localizedDescription }
    }

    private func relayJSON(session: SessionSnapshot, path: String, body: Data) async throws -> RelayJSON {
        guard let origin = ServerOrigin(session.origin), origin.scheme == "https",
              OriginPolicy().permits(origin.normalized) else {
            throw RelayError.authorization("relay enrollment requires a trusted public HTTPS server", code: "https_required")
        }
        let response = try await client.raw(origin: origin.normalized, path: path, method: "POST",
                                            token: session.token, body: body, maximumBytes: 64 * 1024)
        guard (200..<300).contains(response.status) else {
            throw APIError.http(status: response.status, message: response.detail)
        }
        return try RelayJSON.parse(response.data, maxBytes: 64 * 1024)
    }

    private func stableDeviceID(_ fence: IdentityFence) throws -> String {
        if let data = try keychain.read("relay-device-id-v1", fence: fence),
           let id = String(data: data, encoding: .utf8), UUID(uuidString: id) != nil { return id }
        let id = UUID().uuidString
        try keychain.write(Data(id.utf8), purpose: "relay-device-id-v1", fence: fence)
        return id
    }
}
