import Foundation
import SQLite3

public struct StoredRelayJournal: Sendable {
    public let sequence: Int64
    public let journalID: String
    public let remotePath: String
    public let wrapper: Data
    public let receipt: Data?
    public let terminalStatus: String?
}

public struct RelayCursor: Sendable, Equatable {
    public let revision: Int64
    public let authorizationDigest: String
    public let deviceID: String
    public let ackKeyID: String

    public init(revision: Int64, authorizationDigest: String, deviceID: String, ackKeyID: String) {
        self.revision = revision
        self.authorizationDigest = authorizationDigest
        self.deviceID = deviceID
        self.ackKeyID = ackKeyID
    }
}

public struct StoredBaselineBatch: Sendable {
    public let path: String
    public let targetRevision: Int64
    public let authorizationDigest: String
    public let deviceID: String
    public let ackKeyID: String
    public let complete: Bool
    public let data: Data
}

public struct RelayRecord: Sendable {
    public let entity: String
    public let entityID: Int
    public let rowJSON: Data
    public let revision: Int64
}

public enum RelayRecordSection {
    public static let scope: [String: String] = [
        "student": "students", "enrollment": "enrollments", "payment": "payments", "billing": "billing",
    ]
}

/// Relay evidence and inbound cursor state use the same serialized protected connection as
/// the ERP queue. A journal and its receipt are durable before a queue row can be completed.
public extension ERPDatabase {
    func hasPendingRelayJournals(fence: IdentityFence) async throws -> Bool {
        try await asyncOperation { [self] in
            let statement = try prepare("""
                SELECT 1 FROM relay_journals j LEFT JOIN relay_ack_history a
                  ON a.fence=j.fence AND a.journal_id=j.journal_id
                WHERE j.fence=? AND a.journal_id IS NULL LIMIT 1
                """)
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK else { throw lastError() }
            return sqlite3_step(statement) == SQLITE_ROW
        }
    }

    func relayJournal(fence: IdentityFence, sequence: Int64) async throws -> StoredRelayJournal? {
        try await asyncOperation { [self] in
            let statement = try prepare("""
                SELECT j.sequence,j.journal_id,j.remote_path,j.wrapper,a.receipt,a.terminal_status
                FROM relay_journals j LEFT JOIN relay_ack_history a
                  ON a.fence=j.fence AND a.journal_id=j.journal_id
                WHERE j.fence=? AND j.sequence=?
                """)
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK,
                  bind(statement, 2, sequence) == SQLITE_OK,
                  sqlite3_step(statement) == SQLITE_ROW else { return nil }
            return StoredRelayJournal(
                sequence: sqlite3_column_int64(statement, 0), journalID: text(statement, 1),
                remotePath: text(statement, 2), wrapper: blob(statement, 3),
                receipt: optionalBlob(statement, 4), terminalStatus: optionalText(statement, 5))
        }
    }

    func reserveRelayJournal(_ mutation: QueuedMutation, enrollment: RelayEnrollment,
                             projection: RelayMutationProjection.Projection, now: Date) async throws -> StoredRelayJournal {
        try await asyncOperation { [self] in
            try transaction {
                try requireActiveFence(mutation.fence)
                guard enrollment.userID == String(mutation.fence.userID) else {
                    throw RelayError.integrity("enrollment and queue identity differ", code: "device_identity_mismatch")
                }
                guard enrollment.verifiedEnvelope(now: now.unixNow).permissions.contains(where: {
                    $0.entity == projection.entity && $0.operation == "create"
                }) else {
                    throw RelayError.authorization("enrollment does not permit this create operation", code: "permission_denied")
                }
                if let existing = try journalLocked(fence: mutation.fence, sequence: mutation.sequence) { return existing }
                let sequenceStatement = try prepare("""
                    INSERT INTO relay_sequences(fence,next_sequence) VALUES(?,1)
                    ON CONFLICT(fence) DO UPDATE SET next_sequence=next_sequence
                    """)
                defer { sqlite3_finalize(sequenceStatement) }
                guard bind(sequenceStatement, 1, mutation.fence.encoded) == SQLITE_OK,
                      sqlite3_step(sequenceStatement) == SQLITE_DONE else { throw lastError() }
                let sequenceLookup = try prepare("SELECT next_sequence FROM relay_sequences WHERE fence=?")
                defer { sqlite3_finalize(sequenceLookup) }
                guard bind(sequenceLookup, 1, mutation.fence.encoded) == SQLITE_OK,
                      sqlite3_step(sequenceLookup) == SQLITE_ROW else { throw lastError() }
                let sequence = sqlite3_column_int64(sequenceLookup, 0)
                guard sequence <= RelayWire.maxInt64 - 1 else {
                    throw RelayError.validation("relay journal sequence is exhausted", code: "sequence_exhausted")
                }
                let entry = try JournalEntry(entryID: mutation.id.uuidString, entity: projection.entity,
                                             operation: "create", payload: projection.payload,
                                             idempotencyKey: mutation.idempotencyKey)
                let envelope = try enrollment.verifiedEnvelope(now: now.unixNow)
                let journalID = mutation.id.uuidString
                let journal = try Journal.build(envelope: envelope, journalID: journalID, sequence: sequence,
                                                createdAt: now.isoSeconds, entries: [entry]).signed(with: enrollment.uploadSecret)
                let wrapper = try RelayJournalWrapper(envelope: envelope, journal: journal)
                let data = try wrapper.canonicalData()
                let path = try RelayPaths.inbox(deviceID: enrollment.deviceID, sequence: sequence, journalID: journalID)
                let insert = try prepare("""
                    INSERT INTO relay_journals(fence,sequence,journal_id,remote_path,wrapper,created_at)
                    VALUES(?,?,?,?,?,?)
                    """)
                defer { sqlite3_finalize(insert) }
                guard bind(insert, 1, mutation.fence.encoded) == SQLITE_OK,
                      bind(insert, 2, sequence) == SQLITE_OK,
                      bind(insert, 3, journalID) == SQLITE_OK,
                      bind(insert, 4, path) == SQLITE_OK,
                      bind(insert, 5, data) == SQLITE_OK,
                      bind(insert, 6, now) == SQLITE_OK,
                      sqlite3_step(insert) == SQLITE_DONE else { throw lastError() }
                let increment = try prepare("UPDATE relay_sequences SET next_sequence=? WHERE fence=?")
                defer { sqlite3_finalize(increment) }
                guard bind(increment, 1, sequence + 1) == SQLITE_OK,
                      bind(increment, 2, mutation.fence.encoded) == SQLITE_OK,
                      sqlite3_step(increment) == SQLITE_DONE else { throw lastError() }
                return StoredRelayJournal(sequence: sequence, journalID: journalID, remotePath: path,
                                          wrapper: data, receipt: nil, terminalStatus: nil)
            }
        }
    }

    func persistRelayReceipt(fence: IdentityFence, sequence: Int64, receipt: JournalReceipt,
                             now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                try requireActiveFence(fence)
                guard let stored = try journalLocked(fence: fence, sequence: sequence),
                      stored.journalID == receipt.journalID else { throw DatabaseError.rowNotFound }
                let data = try receipt.json.canonicalData(maxBytes: RelayPaths.maxFileBytes)
                if let existing = stored.receipt {
                    guard existing == data, stored.terminalStatus == RelayReceiptDecoder.terminalStatus(receipt) else {
                        throw RelayError.integrity("stored receipt conflicts with a new receipt", code: "receipt_binding_mismatch")
                    }
                    return
                }
                let insert = try prepare("""
                    INSERT INTO relay_ack_history(fence,journal_id,terminal_status,receipt,verified_at) VALUES(?,?,?,?,?)
                    """)
                defer { sqlite3_finalize(insert) }
                guard bind(insert, 1, fence.encoded) == SQLITE_OK,
                      bind(insert, 2, receipt.journalID) == SQLITE_OK,
                      bind(insert, 3, RelayReceiptDecoder.terminalStatus(receipt)) == SQLITE_OK,
                      bind(insert, 4, data) == SQLITE_OK,
                      bind(insert, 5, now) == SQLITE_OK,
                      sqlite3_step(insert) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    func relayCursor(fence: IdentityFence) async throws -> RelayCursor? {
        try await asyncOperation { [self] in
            let statement = try prepare("""
                SELECT revision,authorization_digest,device_id,ack_key_id FROM relay_cursor WHERE fence=?
                """)
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK,
                  sqlite3_step(statement) == SQLITE_ROW else { return nil }
            return RelayCursor(revision: sqlite3_column_int64(statement, 0), authorizationDigest: text(statement, 1),
                               deviceID: text(statement, 2), ackKeyID: text(statement, 3))
        }
    }

    func isAppliedDeltaPath(fence: IdentityFence, path: String) async throws -> Bool {
        try await asyncOperation { [self] in
            let statement = try prepare("SELECT 1 FROM relay_applied_deltas WHERE fence=? AND remote_path=?")
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, path) == SQLITE_OK else { throw lastError() }
            return sqlite3_step(statement) == SQLITE_ROW
        }
    }

    func isAppliedDelta(fence: IdentityFence, path: String, contentID: String) async throws -> Bool {
        try await asyncOperation { [self] in
            let statement = try prepare("SELECT content_id FROM relay_applied_deltas WHERE fence=? AND remote_path=?")
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, path) == SQLITE_OK,
                  sqlite3_step(statement) == SQLITE_ROW else { return false }
            guard text(statement, 0) == contentID else {
                throw RelayError.integrity("immutable delta path changed content", code: "path_content_mismatch")
            }
            return true
        }
    }

    func stageBaselineBatch(fence: IdentityFence, path: String, batch: DeviceDeltaBatch,
                            authorizationDigest: String, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                try requireActiveFence(fence)
                guard batch.baseline, let location = try? RelayPaths.parseDelta(path),
                      location.deviceID == batch.deviceID, location.fromRevision == 0,
                      location.toRevision == batch.toRevision, location.baseline else {
                    throw RelayError.integrity("staged baseline path is not bound to the batch", code: "path_content_mismatch")
                }
                let canonical = try batch.json.canonicalData(maxBytes: RelayPaths.maxFileBytes)
                let lookup = try prepare("SELECT batch FROM relay_baseline_batches WHERE fence=? AND remote_path=?")
                defer { sqlite3_finalize(lookup) }
                guard bind(lookup, 1, fence.encoded) == SQLITE_OK, bind(lookup, 2, path) == SQLITE_OK else { throw lastError() }
                if sqlite3_step(lookup) == SQLITE_ROW {
                    guard blob(lookup, 0) == canonical else {
                        throw RelayError.integrity("baseline path changed content", code: "path_content_mismatch")
                    }
                    return
                }
                let limits = try prepare("SELECT COUNT(*),COALESCE(SUM(length(batch)),0) FROM relay_baseline_batches WHERE fence=?")
                defer { sqlite3_finalize(limits) }
                guard bind(limits, 1, fence.encoded) == SQLITE_OK, sqlite3_step(limits) == SQLITE_ROW,
                      sqlite3_column_int64(limits, 0) < RelayPaths.maxDeltaFiles,
                      sqlite3_column_int64(limits, 1) <= Int64(RelayPaths.maxSyncBytes - canonical.count) else {
                    throw RelayError.validation("staged baseline exceeds the bounded sync budget", code: "size_limit")
                }
                let insert = try prepare("""
                    INSERT INTO relay_baseline_batches(fence,remote_path,target_revision,authorization_digest,device_id,
                                                       ack_key_id,baseline_complete,batch) VALUES(?,?,?,?,?,?,?,?)
                    """)
                defer { sqlite3_finalize(insert) }
                guard bind(insert, 1, fence.encoded) == SQLITE_OK, bind(insert, 2, path) == SQLITE_OK,
                      bind(insert, 3, batch.toRevision) == SQLITE_OK, bind(insert, 4, authorizationDigest) == SQLITE_OK,
                      bind(insert, 5, batch.deviceID) == SQLITE_OK, bind(insert, 6, batch.ackKeyID) == SQLITE_OK,
                      bind(insert, 7, batch.baselineComplete ? 1 : 0) == SQLITE_OK,
                      bind(insert, 8, canonical) == SQLITE_OK, sqlite3_step(insert) == SQLITE_DONE else { throw lastError() }
                for change in batch.changes {
                    guard let row = change.row else { throw RelayError.validation("baseline row is missing", code: "invalid_response") }
                    let rowData = try RelayJSON.object(row).canonicalData(maxBytes: 64 * 1024)
                    let rowInsert = try prepare("""
                        INSERT INTO relay_baseline_rows(fence,remote_path,entity,entity_id,row_json) VALUES(?,?,?,?,?)
                        """)
                    defer { sqlite3_finalize(rowInsert) }
                    guard bind(rowInsert, 1, fence.encoded) == SQLITE_OK, bind(rowInsert, 2, path) == SQLITE_OK,
                          bind(rowInsert, 3, change.entity) == SQLITE_OK, bind(rowInsert, 4, change.entityID) == SQLITE_OK,
                          bind(rowInsert, 5, rowData) == SQLITE_OK, sqlite3_step(rowInsert) == SQLITE_DONE else {
                        throw RelayError.integrity("baseline batch contains a duplicate row identity", code: "duplicate_baseline_row")
                    }
                }
                let rowCount = try prepare("SELECT COUNT(*) FROM relay_baseline_rows WHERE fence=?")
                defer { sqlite3_finalize(rowCount) }
                guard bind(rowCount, 1, fence.encoded) == SQLITE_OK, sqlite3_step(rowCount) == SQLITE_ROW,
                      sqlite3_column_int64(rowCount, 0) <= RelayPaths.maxBaselineRows else {
                    throw RelayError.validation("baseline exceeds the row limit", code: "size_limit")
                }
            }
        }
    }

    func stagedBaselineBatches(fence: IdentityFence, authorizationDigest: String,
                               deviceID: String, ackKeyID: String) async throws -> [StoredBaselineBatch] {
        try await asyncOperation { [self] in
            let statement = try prepare("""
                SELECT remote_path,target_revision,authorization_digest,device_id,ack_key_id,baseline_complete,batch
                FROM relay_baseline_batches WHERE fence=? AND authorization_digest=? AND device_id=? AND ack_key_id=?
                ORDER BY target_revision DESC,remote_path ASC
                """)
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, authorizationDigest) == SQLITE_OK,
                  bind(statement, 3, deviceID) == SQLITE_OK, bind(statement, 4, ackKeyID) == SQLITE_OK else { throw lastError() }
            var result: [StoredBaselineBatch] = []
            while sqlite3_step(statement) == SQLITE_ROW {
                result.append(StoredBaselineBatch(path: text(statement, 0), targetRevision: sqlite3_column_int64(statement, 1),
                                                  authorizationDigest: text(statement, 2), deviceID: text(statement, 3),
                                                  ackKeyID: text(statement, 4), complete: sqlite3_column_int(statement, 5) == 1,
                                                  data: blob(statement, 6)))
            }
            return result
        }
    }

    func baselineRows(fence: IdentityFence, paths: [String]) async throws -> [RelayRecord] {
        try await asyncOperation { [self] in
            var result: [RelayRecord] = []
            for path in paths {
                let statement = try prepare("""
                    SELECT entity,entity_id,row_json FROM relay_baseline_rows WHERE fence=? AND remote_path=?
                    ORDER BY entity ASC,entity_id ASC
                    """)
                guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, path) == SQLITE_OK else {
                    sqlite3_finalize(statement); throw lastError()
                }
                while sqlite3_step(statement) == SQLITE_ROW {
                    result.append(RelayRecord(entity: text(statement, 0), entityID: Int(sqlite3_column_int(statement, 1)),
                                              rowJSON: blob(statement, 2), revision: 0))
                }
                sqlite3_finalize(statement)
            }
            return result
        }
    }

    func discardBaselineBatch(fence: IdentityFence, path: String) async throws {
        try await asyncOperation { [self] in
            try transaction {
                try requireActiveFence(fence)
                let statement = try prepare("DELETE FROM relay_baseline_batches WHERE fence=? AND remote_path=?")
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, path) == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    func applyRelayBaseline(fence: IdentityFence, expectedCursor: RelayCursor?, targetRevision: Int64,
                            authorizationDigest: String, deviceID: String, ackKeyID: String,
                            records: [RelayRecord], paths: [String], allowedEntities: Set<String>, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                try requireActiveFence(fence)
                guard try cursorLocked(fence: fence) == expectedCursor else {
                    throw RelayError.integrity("relay cursor changed during baseline download", code: "cursor_changed")
                }
                guard records.count <= RelayPaths.maxBaselineRows, !paths.isEmpty,
                      Set(records.map { "\($0.entity):\($0.entityID)" }).count == records.count,
                      records.allSatisfy({ allowedEntities.contains($0.entity) }) else {
                    throw RelayError.integrity("baseline rows are duplicated or outside current permissions", code: "authorization_changed")
                }
                let executeDelete = try prepare("DELETE FROM relay_records WHERE fence=?")
                defer { sqlite3_finalize(executeDelete) }
                guard bind(executeDelete, 1, fence.encoded) == SQLITE_OK, sqlite3_step(executeDelete) == SQLITE_DONE else { throw lastError() }
                for record in records {
                    let insert = try prepare("INSERT INTO relay_records(fence,entity,entity_id,row_json,revision) VALUES(?,?,?,?,?)")
                    defer { sqlite3_finalize(insert) }
                    guard bind(insert, 1, fence.encoded) == SQLITE_OK, bind(insert, 2, record.entity) == SQLITE_OK,
                          bind(insert, 3, record.entityID) == SQLITE_OK, bind(insert, 4, record.rowJSON) == SQLITE_OK,
                          bind(insert, 5, targetRevision) == SQLITE_OK, sqlite3_step(insert) == SQLITE_DONE else { throw lastError() }
                }
                try rebuildRelaySnapshotsLocked(fence: fence, entities: Set(RelayWire.createEntities), now: now)
                try writeCursorLocked(revision: targetRevision, authorizationDigest: authorizationDigest,
                                      deviceID: deviceID, ackKeyID: ackKeyID, fence: fence, now: now)
                for path in paths {
                    let batch = try prepare("SELECT batch FROM relay_baseline_batches WHERE fence=? AND remote_path=?")
                    defer { sqlite3_finalize(batch) }
                    guard bind(batch, 1, fence.encoded) == SQLITE_OK, bind(batch, 2, path) == SQLITE_OK,
                          sqlite3_step(batch) == SQLITE_ROW else { throw DatabaseError.rowNotFound }
                    let contentID = try DeviceDeltaBatch(json: try RelayJSON.parse(blob(batch, 0), maxBytes: RelayPaths.maxFileBytes)).contentID
                    try markAppliedLocked(fence: fence, path: path, contentID: contentID, now: now)
                    let remove = try prepare("DELETE FROM relay_baseline_batches WHERE fence=? AND remote_path=?")
                    defer { sqlite3_finalize(remove) }
                    guard bind(remove, 1, fence.encoded) == SQLITE_OK, bind(remove, 2, path) == SQLITE_OK,
                          sqlite3_step(remove) == SQLITE_DONE else { throw lastError() }
                }
            }
        }
    }

    func applyRelayDelta(fence: IdentityFence, expectedCursor: RelayCursor, path: String,
                         batch: DeviceDeltaBatch, authorizationDigest: String,
                         allowedEntities: Set<String>, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                try requireActiveFence(fence)
                guard let current = try cursorLocked(fence: fence), current == expectedCursor,
                      expectedCursor.revision == batch.fromRevision,
                      expectedCursor.authorizationDigest == authorizationDigest,
                      expectedCursor.deviceID == batch.deviceID, expectedCursor.ackKeyID == batch.ackKeyID,
                      batch.changes.allSatisfy({ allowedEntities.contains($0.entity) }) else {
                    throw RelayError.authorization("delta does not match the authorized durable cursor", code: "authorization_changed")
                }
                var affected = Set<String>()
                for change in batch.changes {
                    affected.insert(change.entity)
                    switch change.operation {
                    case "delete":
                        let statement = try prepare("DELETE FROM relay_records WHERE fence=? AND entity=? AND entity_id=? AND revision<?")
                        defer { sqlite3_finalize(statement) }
                        guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, change.entity) == SQLITE_OK,
                              bind(statement, 3, change.entityID) == SQLITE_OK, bind(statement, 4, change.revision!) == SQLITE_OK,
                              sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
                    case "create", "update":
                        let rowData = try RelayJSON.object(change.row!).canonicalData(maxBytes: 64 * 1024)
                        let statement = try prepare("""
                            INSERT INTO relay_records(fence,entity,entity_id,row_json,revision) VALUES(?,?,?,?,?)
                            ON CONFLICT(fence,entity,entity_id) DO UPDATE SET row_json=excluded.row_json,revision=excluded.revision
                            WHERE excluded.revision >= relay_records.revision
                            """)
                        defer { sqlite3_finalize(statement) }
                        guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, change.entity) == SQLITE_OK,
                              bind(statement, 3, change.entityID) == SQLITE_OK, bind(statement, 4, rowData) == SQLITE_OK,
                              bind(statement, 5, change.revision!) == SQLITE_OK, sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
                    default: throw RelayError.validation("unsupported inbound delta operation", code: "invalid_response")
                    }
                }
                try rebuildRelaySnapshotsLocked(fence: fence, entities: affected, now: now)
                let contentID = try batch.contentID
                try markAppliedLocked(fence: fence, path: path, contentID: contentID, now: now)
                try writeCursorLocked(revision: batch.toRevision, authorizationDigest: authorizationDigest,
                                      deviceID: batch.deviceID, ackKeyID: batch.ackKeyID, fence: fence, now: now)
            }
        }
    }

    private func journalLocked(fence: IdentityFence, sequence: Int64) throws -> StoredRelayJournal? {
        let statement = try prepare("""
            SELECT j.sequence,j.journal_id,j.remote_path,j.wrapper,a.receipt,a.terminal_status
            FROM relay_journals j LEFT JOIN relay_ack_history a ON a.fence=j.fence AND a.journal_id=j.journal_id
            WHERE j.fence=? AND j.sequence=?
            """)
        defer { sqlite3_finalize(statement) }
        guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, sequence) == SQLITE_OK,
              sqlite3_step(statement) == SQLITE_ROW else { return nil }
        return StoredRelayJournal(sequence: sqlite3_column_int64(statement, 0), journalID: text(statement, 1),
                                  remotePath: text(statement, 2), wrapper: blob(statement, 3),
                                  receipt: optionalBlob(statement, 4), terminalStatus: optionalText(statement, 5))
    }

    private func requireActiveFence(_ fence: IdentityFence) throws {
        let statement = try prepare("SELECT value_json FROM metadata WHERE key='active_fence' AND fence=?")
        defer { sqlite3_finalize(statement) }
        guard bind(statement, 1, fence.encoded) == SQLITE_OK, sqlite3_step(statement) == SQLITE_ROW,
              text(statement, 0) == fence.encoded else {
            throw RelayError.integrity("identity fence changed before durable relay state could be committed", code: "identity_fence_changed")
        }
    }

    private func cursorLocked(fence: IdentityFence) throws -> RelayCursor? {
        let statement = try prepare("SELECT revision,authorization_digest,device_id,ack_key_id FROM relay_cursor WHERE fence=?")
        defer { sqlite3_finalize(statement) }
        guard bind(statement, 1, fence.encoded) == SQLITE_OK, sqlite3_step(statement) == SQLITE_ROW else { return nil }
        return RelayCursor(revision: sqlite3_column_int64(statement, 0), authorizationDigest: text(statement, 1),
                           deviceID: text(statement, 2), ackKeyID: text(statement, 3))
    }

    private func writeCursorLocked(revision: Int64, authorizationDigest: String, deviceID: String,
                                   ackKeyID: String, fence: IdentityFence, now: Date) throws {
        let statement = try prepare("""
            INSERT INTO relay_cursor(fence,revision,authorization_digest,device_id,ack_key_id,updated_at) VALUES(?,?,?,?,?,?)
            ON CONFLICT(fence) DO UPDATE SET revision=excluded.revision,authorization_digest=excluded.authorization_digest,
              device_id=excluded.device_id,ack_key_id=excluded.ack_key_id,updated_at=excluded.updated_at
            """)
        defer { sqlite3_finalize(statement) }
        guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, revision) == SQLITE_OK,
              bind(statement, 3, authorizationDigest) == SQLITE_OK, bind(statement, 4, deviceID) == SQLITE_OK,
              bind(statement, 5, ackKeyID) == SQLITE_OK, bind(statement, 6, now) == SQLITE_OK,
              sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
    }

    private func markAppliedLocked(fence: IdentityFence, path: String, contentID: String, now: Date) throws {
        let statement = try prepare("""
            INSERT INTO relay_applied_deltas(fence,remote_path,content_id,applied_at) VALUES(?,?,?,?)
            ON CONFLICT(remote_path) DO UPDATE SET content_id=excluded.content_id,applied_at=excluded.applied_at
            WHERE relay_applied_deltas.fence=excluded.fence AND relay_applied_deltas.content_id=excluded.content_id
            """)
        defer { sqlite3_finalize(statement) }
        guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, path) == SQLITE_OK,
              bind(statement, 3, contentID) == SQLITE_OK, bind(statement, 4, now) == SQLITE_OK,
              sqlite3_step(statement) == SQLITE_DONE, changeCount() == 1 else {
            throw RelayError.integrity("delta content conflicts with immutable publication history", code: "conflicting_publication")
        }
    }

    private func rebuildRelaySnapshotsLocked(fence: IdentityFence, entities: Set<String>, now: Date) throws {
        for entity in entities {
            let scope = RelayRecordSection.scope[entity] ?? entity
            let statement = try prepare("""
                SELECT entity_id,row_json FROM relay_records WHERE fence=? AND entity=? ORDER BY entity_id ASC
                """)
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK, bind(statement, 2, entity) == SQLITE_OK else { throw lastError() }
            var rows: [RelayJSON] = []
            while sqlite3_step(statement) == SQLITE_ROW {
                rows.append(try RelayJSON.parse(blob(statement, 1), maxBytes: 64 * 1024))
            }
            let data = try RelayJSON.object([scope: .array(rows)]).canonicalData(maxBytes: 64 * 1024 * 1024)
            let snapshot = try prepare("""
                INSERT INTO snapshots(scope,fence,updated_at,body_json) VALUES(?,?,?,?)
                ON CONFLICT(scope,fence) DO UPDATE SET updated_at=excluded.updated_at,body_json=excluded.body_json
                """)
            defer { sqlite3_finalize(snapshot) }
            guard bind(snapshot, 1, scope) == SQLITE_OK, bind(snapshot, 2, fence.encoded) == SQLITE_OK,
                  bind(snapshot, 3, now) == SQLITE_OK, bind(snapshot, 4, data) == SQLITE_OK,
                  sqlite3_step(snapshot) == SQLITE_DONE else { throw lastError() }
        }
    }

    private func blob(_ statement: OpaquePointer, _ column: Int32) -> Data {
        guard sqlite3_column_type(statement, column) != SQLITE_NULL else { return Data() }
        let count = sqlite3_column_bytes(statement, column)
        guard let pointer = sqlite3_column_blob(statement, column), count > 0 else { return Data() }
        return Data(bytes: pointer, count: Int(count))
    }

    private func optionalBlob(_ statement: OpaquePointer, _ column: Int32) -> Data? {
        sqlite3_column_type(statement, column) == SQLITE_NULL ? nil : blob(statement, column)
    }
}

private extension Date {
    var unixNow: Int64 { Int64(timeIntervalSince1970) }
    var isoSeconds: String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: self)
    }
}

