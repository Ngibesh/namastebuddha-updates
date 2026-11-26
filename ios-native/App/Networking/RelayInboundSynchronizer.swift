import Foundation

public struct RelaySyncResult: Sendable, Equatable {
    public let appliedDeltas: Int
    public let baselineRevision: Int64?
    public let rebaselineRequired: Bool

    public init(appliedDeltas: Int = 0, baselineRevision: Int64? = nil, rebaselineRequired: Bool = false) {
        self.appliedDeltas = appliedDeltas
        self.baselineRevision = baselineRevision
        self.rebaselineRequired = rebaselineRequired
    }
}

/// Fetches only canonical, signed publications for the enrolled identity. Remote files are
/// staged before use, while cursor/record/snapshot changes commit in one SQLite transaction.
public actor RelayInboundSynchronizer {
    private let database: ERPDatabase
    private let keychain: OneDriveKeychainStore
    private let files: any RelayFileTransport
    private let rebaselineCodes: Set<String> = [
        "cursor_gap", "conflicting_publication", "path_content_mismatch", "delta_key_binding_mismatch",
        "authorization_changed", "duplicate_baseline_row", "cursor_changed", "invalid_signature",
    ]

    public init(database: ERPDatabase, keychain: OneDriveKeychainStore = .shared,
                files: any RelayFileTransport) {
        self.database = database
        self.keychain = keychain
        self.files = files
    }

    /// Background-safe strict permission verification; cached permissions never authorize sync.
    public func sync(session: SessionSnapshot) async throws -> RelaySyncResult {
        let value: JSONValue = try await SecureAPIClient.shared.json(origin: session.origin, path: "/api/auth/me",
                                                                     token: session.token)
        guard let rawUser = value["user"], let data = try? rawUser.jsonData(),
              let user = try? JSONDecoder().decode(ERPUser.self, from: data) else {
            throw RelayError.authorization("live ERP identity could not be verified", code: "authorization_changed")
        }
        return try await sync(session: session, user: user)
    }

    public func sync(session: SessionSnapshot, user: ERPUser) async throws -> RelaySyncResult {
        let fence = session.fence
        guard user.id == fence.userID, user.username == fence.username,
              let enrollment = try keychain.enrollment(fence), enrollment.userID == String(user.id) else {
            throw RelayError.authorization("live ERP identity does not match relay enrollment", code: "authorization_changed")
        }
        let now = Int64(Date().timeIntervalSince1970)
        let envelope = try enrollment.verifiedEnvelope(now: now)
        let digest = try RelayPermissions.authorizationDigest(user)
        let allowed = RelayPermissions.allowedInboundEntities(user)
        guard Set(envelope.permissions.map(\.entity)).isSuperset(of: allowed) else {
            throw RelayError.authorization("live permissions exceed the signed enrollment", code: "authorization_changed")
        }
        try await files.ensureLayout()
        let folder = try RelayPaths.deviceDeltaFolder(deviceID: enrollment.deviceID)
        var listing = try await listAll(folder: folder)
        var cursor = try await database.relayCursor(fence: fence)
        var applied = 0
        var baselineRevision: Int64?

        // A previously staged, completed baseline is usable only while every one of its
        // immutable paths is still present in a fresh bounded listing.
        if cursor?.authorizationDigest != digest || cursor?.deviceID != enrollment.deviceID
            || cursor?.ackKeyID != enrollment.activeACKKey.keyID || cursor == nil {
            if let result = try await applyStagedBaseline(session: session, enrollment: enrollment,
                                                          digest: digest, allowed: allowed, listing: listing,
                                                          expectedCursor: cursor) {
                baselineRevision = result
                cursor = try await database.relayCursor(fence: fence)
                listing = try await listAll(folder: folder)
            }
        }

        if !cursorMatches(cursor, digest: digest, deviceID: enrollment.deviceID, ackKeyID: enrollment.activeACKKey.keyID) {
            let result = try await downloadBaseline(session: session, enrollment: enrollment,
                                                    digest: digest, allowed: allowed, listing: listing,
                                                    expectedCursor: cursor)
            baselineRevision = result
            cursor = try await database.relayCursor(fence: fence)
            listing = try await listAll(folder: folder)
            if result == nil { return RelaySyncResult(baselineRevision: nil, rebaselineRequired: true) }
        }

        while let current = cursor {
            var candidates: [(location: RelayPaths.DeltaLocation, file: GraphRemoteFile)] = []
            var seenPaths = Set<String>()
            for file in listing where !file.isFolder {
                let location = try RelayPaths.parseDelta(file.path)
                guard location.deviceID == enrollment.deviceID, !location.baseline else { continue }
                if try await database.isAppliedDeltaPath(fence: fence, path: file.path) { continue }
                guard location.toRevision > current.revision, seenPaths.insert(file.path).inserted else { continue }
                candidates.append((location, file))
            }
            if candidates.isEmpty { break }
            let ready = candidates.filter { $0.location.fromRevision == current.revision }
            if ready.isEmpty { return RelaySyncResult(appliedDeltas: applied, baselineRevision: baselineRevision, rebaselineRequired: true) }
            let destinations = Set(ready.map { $0.location.toRevision })
            guard destinations.count == 1, ready.count == 1 else {
                return RelaySyncResult(appliedDeltas: applied, baselineRevision: baselineRevision, rebaselineRequired: true)
            }
            let selected = ready[0]
            do {
                let data = try await files.get(selected.file.path)
                let batch = try RelayDeltaDecoder.decode(data, expectedPath: selected.file.path,
                                                         secret: enrollment.activeACKKey.secret,
                                                         deviceID: enrollment.deviceID, userID: enrollment.userID,
                                                         ackKey: enrollment.activeACKKey, now: now)
                try await database.applyRelayDelta(fence: fence, expectedCursor: current, path: selected.file.path,
                                                   batch: batch, authorizationDigest: digest,
                                                   allowedEntities: allowed, now: Date())
                cursor = try await database.relayCursor(fence: fence)
                applied += 1
                listing = try await listAll(folder: folder)
            } catch let error as RelayError where rebaselineCodes.contains(error.code) {
                return RelaySyncResult(appliedDeltas: applied, baselineRevision: baselineRevision, rebaselineRequired: true)
            }
        }
        return RelaySyncResult(appliedDeltas: applied, baselineRevision: baselineRevision)
    }

    private func applyStagedBaseline(session: SessionSnapshot, enrollment: RelayEnrollment,
                                     digest: String, allowed: Set<String>, listing: [GraphRemoteFile],
                                     expectedCursor: RelayCursor?) async throws -> Int64? {
        let batches = try await database.stagedBaselineBatches(fence: session.fence, authorizationDigest: digest,
                                                               deviceID: enrollment.deviceID,
                                                               ackKeyID: enrollment.activeACKKey.keyID)
        let remotePaths = Set(listing.map(\.path))
        let targets = Set(batches.filter { remotePaths.contains($0.path) }.map(\.targetRevision))
        for target in targets.sorted(where: { $0 > $1 }) {
            let group = batches.filter { remotePaths.contains($0.path) && $0.targetRevision == target }
            guard group.contains(where: \.complete), group.filter(\.complete).count == 1,
                  Set(group.map(\.path)) == Set(listing.filter {
                      (try? RelayPaths.parseDelta($0.path))?.baseline == true
                        && (try? RelayPaths.parseDelta($0.path))?.toRevision == target
                  }.map(\.path)) else { continue }
            do {
                return try await commitBaseline(session: session, enrollment: enrollment, digest: digest,
                                                allowed: allowed, expectedCursor: expectedCursor, target: target, group: group)
            } catch let error as RelayError where rebaselineCodes.contains(error.code) { return nil }
        }
        return nil
    }

    private func downloadBaseline(session: SessionSnapshot, enrollment: RelayEnrollment,
                                  digest: String, allowed: Set<String>, listing: [GraphRemoteFile],
                                  expectedCursor: RelayCursor?) async throws -> Int64? {
        var baselines: [(location: RelayPaths.DeltaLocation, file: GraphRemoteFile)] = []
        for file in listing where !file.isFolder {
            let location = try RelayPaths.parseDelta(file.path)
            guard location.deviceID == enrollment.deviceID, location.baseline,
                  let size = file.size, size <= RelayPaths.maxFileBytes else { continue }
            if try await database.isAppliedDeltaPath(fence: session.fence, path: file.path) { continue }
            if let cursor = expectedCursor, cursorMatches(cursor, digest: digest, deviceID: enrollment.deviceID,
                                                          ackKeyID: enrollment.activeACKKey.keyID),
               location.toRevision < cursor.revision { continue }
            baselines.append((location, file))
        }
        guard let target = baselines.map(\.location.toRevision).max() else { return nil }
        let selected = baselines.filter { $0.location.toRevision == target }
        let before = try manifest(selected.map(\.file))
        var spent = 0
        for item in selected {
            do {
                let data = try await files.get(item.file.path)
                spent += data.count
                guard spent <= RelayPaths.maxSyncBytes else {
                    throw RelayError.validation("baseline exceeds the sync byte budget", code: "size_limit")
                }
                let batch = try RelayDeltaDecoder.decode(data, expectedPath: item.file.path,
                                                         secret: enrollment.activeACKKey.secret,
                                                         deviceID: enrollment.deviceID, userID: enrollment.userID,
                                                         ackKey: enrollment.activeACKKey, now: Int64(Date().timeIntervalSince1970))
                try await database.stageBaselineBatch(fence: session.fence, path: item.file.path, batch: batch,
                                                      authorizationDigest: digest, now: Date())
            } catch let error as RelayError where rebaselineCodes.contains(error.code) {
                return nil
            }
        }
        // Baseline filenames have no ordinal. A stable manifest and one completion marker are
        // therefore required before the union of chunks can replace the previous snapshot.
        let afterListing = try await listAll(folder: try RelayPaths.deviceDeltaFolder(deviceID: enrollment.deviceID))
        let after = try manifest(afterListing.filter {
            guard let location = try? RelayPaths.parseDelta($0.path) else { return false }
            return location.baseline && location.toRevision == target
        })
        guard before == after else { return nil }
        let group = try await database.stagedBaselineBatches(fence: session.fence, authorizationDigest: digest,
                                                             deviceID: enrollment.deviceID,
                                                             ackKeyID: enrollment.activeACKKey.keyID)
            .filter { $0.targetRevision == target }
        guard group.count == selected.count, group.filter(\.complete).count == 1,
              Set(group.map(\.path)) == Set(selected.map(\.file.path)) else { return nil }
        do {
            return try await commitBaseline(session: session, enrollment: enrollment, digest: digest,
                                            allowed: allowed, expectedCursor: expectedCursor, target: target, group: group)
        } catch let error as RelayError where rebaselineCodes.contains(error.code) { return nil }
    }

    private func commitBaseline(session: SessionSnapshot, enrollment: RelayEnrollment,
                                digest: String, allowed: Set<String>, expectedCursor: RelayCursor?,
                                target: Int64, group: [StoredBaselineBatch]) async throws -> Int64 {
        let records = try await database.baselineRows(fence: session.fence, paths: group.map(\.path))
        try await database.applyRelayBaseline(fence: session.fence, expectedCursor: expectedCursor,
                                              targetRevision: target, authorizationDigest: digest,
                                              deviceID: enrollment.deviceID, ackKeyID: enrollment.activeACKKey.keyID,
                                              records: records, paths: group.map(\.path), allowedEntities: allowed, now: Date())
        return target
    }

    private func listAll(folder: String) async throws -> [GraphRemoteFile] {
        var cursor: String?
        var cursors = Set<String>()
        var files: [GraphRemoteFile] = []
        var names = Set<String>()
        for _ in 0..<RelayPaths.maxListPages {
            let page = try await files.listPage(folder, cursor: cursor, pageSize: RelayPaths.maxPageSize)
            for file in page.items {
                guard !file.isFolder, names.insert(file.name).inserted,
                      let size = file.size, size <= RelayPaths.maxFileBytes else {
                    throw RelayError.validation("delta listing contains an invalid, duplicate, or oversized item", code: "invalid_response")
                }
                _ = try RelayPaths.validateFile(file.path)
                files.append(file)
            }
            guard files.count <= RelayPaths.maxDeltaFiles else {
                throw RelayError.validation("delta listing exceeds the file-count limit", code: "size_limit")
            }
            guard let next = page.nextCursor else {
                return files.sorted { $0.path.unicodeScalars.lexicographicallyPrecedes($1.path.unicodeScalars) }
            }
            guard cursors.insert(next).inserted else {
                throw RelayError.validation("Graph listing cursor cycle was detected", code: "invalid_response")
            }
            cursor = next
        }
        throw RelayError.validation("Graph listing exceeds the page limit", code: "size_limit")
    }

    private func manifest(_ files: [GraphRemoteFile]) throws -> [String] {
        try files.map { file in
            let size = try RelayValidation.integerValue(file.size ?? -1, "remote size", minimum: 0)
            let id = file.id ?? ""
            return "\(file.path)\0\(id)\0\(size)"
        }.sorted()
    }

    private func cursorMatches(_ cursor: RelayCursor?, digest: String, deviceID: String, ackKeyID: String) -> Bool {
        cursor?.authorizationDigest == digest && cursor?.deviceID == deviceID && cursor?.ackKeyID == ackKeyID
    }
}
