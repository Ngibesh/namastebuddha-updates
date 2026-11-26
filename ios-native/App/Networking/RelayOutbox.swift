import Foundation

/// Serializes local credential and durable-journal transitions. Network I/O must always run
/// after the closure returns; an async gate avoids blocking a thread across database awaits.
actor RelayCredentialLock {
    static let shared = RelayCredentialLock()
    private var held = false
    private var waiters: [CheckedContinuation<Void, Never>] = []

    func withLock<T>(_ work: () async throws -> T) async throws -> T {
        await acquire()
        do {
            let value = try await work()
            release()
            return value
        } catch {
            release()
            throw error
        }
    }

    private func acquire() async {
        guard held else { held = true; return }
        await withCheckedContinuation { waiters.append($0) }
    }

    private func release() {
        if waiters.isEmpty {
            held = false
        } else {
            waiters.removeFirst().resume()
        }
    }
}

struct PreparedRelayDelivery: Sendable {
    let stored: StoredRelayJournal
    let enrollment: RelayEnrollment
}

/// A durable journal is relay-only once reserved. Network and authorization failures are
/// retried; there is deliberately no direct-HTTP fallback after signed evidence exists.
public actor RelayOutboxCoordinator {
    private let database: ERPDatabase
    private let keychain: OneDriveKeychainStore
    private let files: any RelayFileTransport

    public init(database: ERPDatabase, keychain: OneDriveKeychainStore = .shared,
                files: any RelayFileTransport) {
        self.database = database
        self.keychain = keychain
        self.files = files
    }

    public func send(_ mutation: QueuedMutation, projection: RelayMutationProjection.Projection,
                     now: Date = Date()) async throws -> APIHTTPResult {
        let prepared = try await RelayCredentialLock.shared.withLock {
            try await Self.prepare(mutation, projection: projection, database: database, keychain: keychain, now: now)
        }
        guard let prepared else {
            throw RelayError.authentication("relay enrollment is not usable", code: "reauthorization_required")
        }
        return try await sendStored(mutation, stored: prepared.stored, enrollment: prepared.enrollment, now: now)
    }

    // Callers hold RelayCredentialLock. This method performs only local durable-state work.
    nonisolated static func prepare(_ mutation: QueuedMutation, projection: RelayMutationProjection.Projection?,
                                    database: ERPDatabase, keychain: OneDriveKeychainStore,
                                    now: Date) async throws -> PreparedRelayDelivery? {
        if let existing = try await database.relayJournal(fence: mutation.fence, sequence: mutation.sequence) {
            guard let enrollment = try keychain.enrollment(mutation.fence) else {
                throw RelayError.authentication("relay enrollment is missing", code: "reauthorization_required")
            }
            guard enrollment.userID == String(mutation.fence.userID) else {
                throw RelayError.integrity("enrollment and queue identity differ", code: "device_identity_mismatch")
            }
            return PreparedRelayDelivery(stored: existing, enrollment: enrollment)
        }
        guard let projection,
              let enrollment = try? keychain.enrollment(mutation.fence),
              enrollment.userID == String(mutation.fence.userID),
              (try? enrollment.verifiedEnvelope(now: now.unixNow))?.permissions.contains(where: {
                  $0.entity == projection.entity && $0.operation == "create"
              }) == true else {
            return nil
        }
        let stored = try await database.reserveRelayJournal(mutation, enrollment: enrollment, projection: projection, now: now)
        return PreparedRelayDelivery(stored: stored, enrollment: enrollment)
    }

    public func sendStored(_ mutation: QueuedMutation, stored: StoredRelayJournal,
                           enrollment: RelayEnrollment, now: Date = Date()) async throws -> APIHTTPResult {
        guard stored.journalID == mutation.id.uuidString, stored.sequence == mutation.sequence else {
            throw RelayError.integrity("queue mutation and durable journal differ", code: "journal_binding_mismatch")
        }
        let wrapper = try RelayJournalWrapper.decode(
            stored.wrapper, expectedPath: stored.remotePath, secret: enrollment.uploadSecret,
            deviceID: enrollment.deviceID, userID: enrollment.userID, keyID: enrollment.keyID,
            revocation: try RevocationState(revoked: false, revocationVersion: 0), now: now.unixNow)
        if let receiptData = stored.receipt {
            let receipt = try JournalReceipt(json: try RelayJSON.parse(receiptData, maxBytes: RelayPaths.maxFileBytes))
            _ = try RelayReceiptDecoder.decode(receiptData, wrapper: wrapper, ackKeys: enrollment.ackKeys, now: now.unixNow)
            return result(stored.terminalStatus ?? RelayReceiptDecoder.terminalStatus(receipt), receipt: receiptData)
        }
        // Always upload the exact previously committed bytes, never a reconstructed journal.
        try await files.putImmutable(stored.remotePath, payload: stored.wrapper)
        let receiptPath = try RelayPaths.acknowledgement(deviceID: enrollment.deviceID, journalID: stored.journalID)
        let data: Data
        do { data = try await files.get(receiptPath) }
        catch let error as RelayError where error.code == "not_found" {
            throw RelayError.validation("relay acknowledgement is not available yet", code: "pending_acknowledgement")
        }
        let receipt = try RelayReceiptDecoder.decode(data, wrapper: wrapper, ackKeys: enrollment.ackKeys, now: now.unixNow)
        try await database.persistRelayReceipt(fence: mutation.fence, sequence: mutation.sequence,
                                               receipt: receipt, now: now)
        return result(RelayReceiptDecoder.terminalStatus(receipt), receipt: data)
    }

    private func result(_ status: String, receipt: Data) -> APIHTTPResult {
        let successful = status == "applied" || status == "duplicate"
        return APIHTTPResult(status: successful ? 200 : 409, data: receipt)
    }
}

/// Selects exactly one delivery path. Existing journals always remain on OneDrive, including
/// after disconnect or enrollment changes; other mutations retain the established direct path.
public struct RoutedMutationTransport: MutationTransport {
    private let database: ERPDatabase
    private let keychain: OneDriveKeychainStore
    private let live: any MutationTransport
    private let fileFactory: @Sendable (IdentityFence) -> any RelayFileTransport

    public init(database: ERPDatabase, keychain: OneDriveKeychainStore = .shared,
                live: any MutationTransport = LiveMutationTransport(),
                fileFactory: @escaping @Sendable (IdentityFence) -> any RelayFileTransport = { fence in
                    GraphRelayTransport(fence: fence)
                }) {
        self.database = database
        self.keychain = keychain
        self.live = live
        self.fileFactory = fileFactory
    }

    public func send(_ mutation: QueuedMutation, token: String) async throws -> APIHTTPResult {
        let now = Date()
        let prepared = try await RelayCredentialLock.shared.withLock {
            try await RelayOutboxCoordinator.prepare(mutation, projection: RelayMutationProjection.project(mutation),
                                                     database: database, keychain: keychain, now: now)
        }
        guard let prepared else { return try await live.send(mutation, token: token) }
        let coordinator = RelayOutboxCoordinator(database: database, keychain: keychain,
                                                 files: fileFactory(mutation.fence))
        // Graph upload, receipt retrieval, and direct HTTP all happen after the local gate.
        return try await coordinator.sendStored(mutation, stored: prepared.stored,
                                                enrollment: prepared.enrollment, now: now)
    }
}

private extension Date {
    var unixNow: Int64 { Int64(timeIntervalSince1970) }
}
