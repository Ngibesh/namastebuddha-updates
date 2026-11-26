import Foundation
import SQLite3

public enum DatabaseError: Error, LocalizedError {
    case openFailed(String)
    case sqlFailed(String)
    case rowNotFound

    public var errorDescription: String? {
        switch self {
        case .openFailed(let message), .sqlFailed(let message): return message
        case .rowNotFound: return "The requested offline record was not found."
        }
    }
}

private let sqliteTransient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

/// One protected SQLite connection serializes every queue/cache transaction.
/// Queue claim -> send -> acknowledgement is separated so a process crash is safely replayable
/// under the same persisted UUID Idempotency-Key.
public final class ERPDatabase: @unchecked Sendable, OutboxStore {
    private var connection: OpaquePointer?
    private let serial = DispatchQueue(label: "com.namastebuddha.ios.sqlite", qos: .utility)
    private let retryPolicy = RetryPolicy()

    public static func applicationSupportURL() throws -> URL {
        let base = try FileManager.default.url(for: .applicationSupportDirectory,
                                                in: .userDomainMask,
                                                appropriateFor: nil,
                                                create: true)
        let directory = base.appendingPathComponent("NamasteBuddha", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                                              ofItemAtPath: directory.path)
        return directory.appendingPathComponent("offline.sqlite")
    }

    public convenience init() throws {
        try self.init(url: Self.applicationSupportURL())
    }

    public init(url: URL) throws {
        let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX
        let status = sqlite3_open_v2(url.path, &connection, flags, nil)
        guard status == SQLITE_OK, connection != nil else {
            let message = connection.flatMap { String(cString: sqlite3_errmsg($0)) } ?? "SQLite open failed"
            connection.map { sqlite3_close($0) }
            connection = nil
            throw DatabaseError.openFailed(message)
        }
        do {
            try execute("PRAGMA journal_mode=WAL")
            try execute("PRAGMA synchronous=FULL")
            try execute("PRAGMA foreign_keys=ON")
            try execute("PRAGMA busy_timeout=5000")
            try migrate()
            try FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                                                  ofItemAtPath: url.path)
        } catch {
            sqlite3_close(connection)
            connection = nil
            throw error
        }
    }

    deinit { connection.map { sqlite3_close($0) } }

    private func migrate() throws {
        try execute("""
            CREATE TABLE IF NOT EXISTS queue (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                body_json TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                fence TEXT NOT NULL,
                created_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at REAL NOT NULL,
                lease_until REAL,
                state TEXT NOT NULL DEFAULT 'pending',
                last_http_status INTEGER,
                last_error TEXT,
                acknowledgement_json TEXT,
                completed_at REAL
            );
            CREATE INDEX IF NOT EXISTS queue_fence_order ON queue(fence, state, sequence);
            CREATE TABLE IF NOT EXISTS snapshots (
                scope TEXT NOT NULL,
                fence TEXT NOT NULL,
                updated_at REAL NOT NULL,
                body_json TEXT NOT NULL,
                PRIMARY KEY(scope, fence)
            );
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT NOT NULL,
                fence TEXT NOT NULL,
                updated_at REAL NOT NULL,
                value_json TEXT NOT NULL,
                PRIMARY KEY(key, fence)
            );
            CREATE TABLE IF NOT EXISTS relay_sequences (
                fence TEXT PRIMARY KEY,
                next_sequence INTEGER NOT NULL CHECK(next_sequence > 0)
            );
            CREATE TABLE IF NOT EXISTS relay_journals (
                fence TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                journal_id TEXT NOT NULL,
                remote_path TEXT NOT NULL,
                wrapper BLOB NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(fence, sequence),
                UNIQUE(fence, journal_id),
                UNIQUE(fence, remote_path)
            );
            CREATE TABLE IF NOT EXISTS relay_ack_history (
                fence TEXT NOT NULL,
                journal_id TEXT NOT NULL,
                terminal_status TEXT NOT NULL,
                receipt BLOB NOT NULL,
                verified_at REAL NOT NULL,
                PRIMARY KEY(fence, journal_id),
                FOREIGN KEY(fence, journal_id) REFERENCES relay_journals(fence, journal_id)
            );
            CREATE TABLE IF NOT EXISTS relay_cursor (
                fence TEXT PRIMARY KEY,
                revision INTEGER NOT NULL CHECK(revision >= 0),
                authorization_digest TEXT NOT NULL,
                device_id TEXT NOT NULL,
                ack_key_id TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS relay_baseline_batches (
                fence TEXT NOT NULL,
                remote_path TEXT NOT NULL,
                target_revision INTEGER NOT NULL CHECK(target_revision >= 0),
                authorization_digest TEXT NOT NULL,
                device_id TEXT NOT NULL,
                ack_key_id TEXT NOT NULL,
                baseline_complete INTEGER NOT NULL CHECK(baseline_complete IN (0,1)),
                batch BLOB NOT NULL,
                PRIMARY KEY(fence, remote_path)
            );
            CREATE TABLE IF NOT EXISTS relay_baseline_rows (
                fence TEXT NOT NULL,
                remote_path TEXT NOT NULL,
                entity TEXT NOT NULL,
                entity_id INTEGER NOT NULL,
                row_json TEXT NOT NULL,
                PRIMARY KEY(fence, remote_path, entity, entity_id),
                FOREIGN KEY(fence, remote_path) REFERENCES relay_baseline_batches(fence, remote_path) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS relay_applied_deltas (
                fence TEXT NOT NULL,
                remote_path TEXT PRIMARY KEY,
                content_id TEXT NOT NULL,
                applied_at REAL NOT NULL,
                UNIQUE(fence, content_id)
            );
            CREATE TABLE IF NOT EXISTS relay_records (
                fence TEXT NOT NULL,
                entity TEXT NOT NULL,
                entity_id INTEGER NOT NULL,
                row_json TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK(revision >= 0),
                PRIMARY KEY(fence, entity, entity_id)
            );
            CREATE INDEX IF NOT EXISTS relay_applied_deltas_fence ON relay_applied_deltas(fence);
            """)
    }

    func lastError() -> DatabaseError {
        .sqlFailed(connection.map { String(cString: sqlite3_errmsg($0)) } ?? "Unknown SQLite error")
    }

    func execute(_ sql: String) throws {
        guard sqlite3_exec(connection, sql, nil, nil, nil) == SQLITE_OK else { throw lastError() }
    }

    func transaction<T>(_ work: () throws -> T) throws -> T {
        guard sqlite3_exec(connection, "BEGIN IMMEDIATE", nil, nil, nil) == SQLITE_OK else { throw lastError() }
        var committed = false
        defer { if !committed { sqlite3_exec(connection, "ROLLBACK", nil, nil, nil) } }
        let value = try work()
        guard sqlite3_exec(connection, "COMMIT", nil, nil, nil) == SQLITE_OK else { throw lastError() }
        committed = true
        return value
    }

    func prepare(_ sql: String) throws -> OpaquePointer {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(connection, sql, -1, &statement, nil) == SQLITE_OK, let statement else {
            throw lastError()
        }
        return statement
    }

    @discardableResult
    func bind(_ statement: OpaquePointer, _ index: Int32, _ value: String?) -> Int32 {
        guard let data = value?.data(using: .utf8) else { return sqlite3_bind_null(statement, index) }
        return data.withUnsafeBytes { sqlite3_bind_text(statement, index, $0.baseAddress?.assumingMemoryBound(to: CChar.self), Int32(data.count), sqliteTransient) }
    }

    func bind(_ statement: OpaquePointer, _ index: Int32, _ value: Int) -> Int32 {
        sqlite3_bind_int64(statement, index, Int64(value))
    }

    func bind(_ statement: OpaquePointer, _ index: Int32, _ value: Int64) -> Int32 {
        sqlite3_bind_int64(statement, index, value)
    }

    func bind(_ statement: OpaquePointer, _ index: Int32, _ value: Double) -> Int32 {
        sqlite3_bind_double(statement, index, value)
    }

    func bind(_ statement: OpaquePointer, _ index: Int32, _ value: Date) -> Int32 {
        bind(statement, index, value.timeIntervalSince1970)
    }

    func text(_ statement: OpaquePointer, _ column: Int32) -> String {
        guard let pointer = sqlite3_column_text(statement, column) else { return "" }
        return String(cString: pointer)
    }

    func optionalText(_ statement: OpaquePointer, _ column: Int32) -> String? {
        guard sqlite3_column_type(statement, column) != SQLITE_NULL,
              let pointer = sqlite3_column_text(statement, column) else { return nil }
        return String(cString: pointer)
    }

    private func journalWrapperData(_ statement: OpaquePointer, _ column: Int32) -> Data {
        guard sqlite3_column_type(statement, column) != SQLITE_NULL else { return Data() }
        let count = sqlite3_column_bytes(statement, column)
        guard let pointer = sqlite3_column_blob(statement, column), count > 0 else { return Data() }
        return Data(bytes: pointer, count: Int(count))
    }

    private func mutation(_ statement: OpaquePointer) throws -> QueuedMutation {
        let fenceText = text(statement, 8)
        let parts = fenceText.split(separator: "|", maxSplits: 2, omittingEmptySubsequences: false)
        guard parts.count == 3, let userID = Int(parts[1]) else { throw DatabaseError.sqlFailed("Corrupt identity fence in offline queue") }
        let status = sqlite3_column_type(statement, 16) == SQLITE_NULL ? nil : Int(sqlite3_column_int(statement, 16))
        let lease = sqlite3_column_type(statement, 12) == SQLITE_NULL ? nil : Date(timeIntervalSince1970: sqlite3_column_double(statement, 12))
        let completed = sqlite3_column_type(statement, 19) == SQLITE_NULL ? nil : Date(timeIntervalSince1970: sqlite3_column_double(statement, 19))
        guard let id = UUID(uuidString: text(statement, 1)) else {
            throw DatabaseError.sqlFailed("Corrupt mutation UUID in offline queue")
        }
        return QueuedMutation(
            id: id,
            kind: MutationKind(rawValue: text(statement, 2)) ?? .generic,
            title: text(statement, 3), method: text(statement, 4), path: text(statement, 5),
            bodyJSON: text(statement, 6), idempotencyKey: text(statement, 7),
            fence: IdentityFence(origin: String(parts[0]), userID: userID, username: String(parts[2])),
            sequence: sqlite3_column_int64(statement, 0), createdAt: Date(timeIntervalSince1970: sqlite3_column_double(statement, 9)),
            attempts: Int(sqlite3_column_int(statement, 10)), nextAttemptAt: Date(timeIntervalSince1970: sqlite3_column_double(statement, 11)),
            leaseUntil: lease, state: QueueState(rawValue: text(statement, 13)) ?? .failed,
            lastHTTPStatus: status, lastError: optionalText(statement, 17),
            acknowledgementJSON: optionalText(statement, 18), completedAt: completed)
    }

    private func requireID(_ id: UUID, _ mutation: QueuedMutation) throws {
        guard mutation.id.uuidString.lowercased() == id.uuidString.lowercased() else { throw DatabaseError.sqlFailed("Queue row identity mismatch") }
    }

    public func activate(fence: IdentityFence, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let statement = try prepare("UPDATE queue SET state='fenced', lease_until=NULL WHERE fence<>? AND state IN ('pending','sending','failed')")
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, fence.encoded) == SQLITE_OK else { throw lastError() }
                guard sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
                let metadata = try prepare("INSERT OR REPLACE INTO metadata(key,fence,updated_at,value_json) VALUES('active_fence',?,?,?)")
                defer { sqlite3_finalize(metadata) }
                guard bind(metadata, 1, fence.encoded) == SQLITE_OK,
                      bind(metadata, 2, now) == SQLITE_OK,
                      bind(metadata, 3, fence.encoded) == SQLITE_OK else { throw lastError() }
                guard sqlite3_step(metadata) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    public func enqueue(_ descriptor: MutationDescriptor, fence: IdentityFence, now: Date) async throws -> QueuedMutation {
        try await asyncOperation { [self] in
            try transaction {
                let body = try JSONEncoder().encode(descriptor.body)
                guard let bodyJSON = String(data: body, encoding: .utf8) else { throw DatabaseError.sqlFailed("Queued payload is not valid UTF-8") }
                let statement = try prepare("""
                    INSERT INTO queue(id,kind,title,method,path,body_json,idempotency_key,fence,created_at,next_attempt_at,state)
                    VALUES(?,?,?,?,?,?,?,?,?,?,'pending')
                    """)
                defer { sqlite3_finalize(statement) }
                let values: [String] = [UUID().uuidString, descriptor.kind.rawValue, descriptor.title,
                                        descriptor.method, descriptor.path, bodyJSON, UUID().uuidString,
                                        fence.encoded]
                for (offset, value) in values.enumerated() {
                    guard bind(statement, Int32(offset + 1), value) == SQLITE_OK else { throw lastError() }
                }
                guard bind(statement, 9, now) == SQLITE_OK, bind(statement, 10, now) == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
                let lookup = try prepare("SELECT * FROM queue WHERE sequence=last_insert_rowid()")
                defer { sqlite3_finalize(lookup) }
                guard sqlite3_step(lookup) == SQLITE_ROW else { throw lastError() }
                return try mutation(lookup)
            }
        }
    }

    public func entries(fence: IdentityFence) async throws -> [QueuedMutation] {
        try await asyncOperation { [self] in
            let statement = try prepare("SELECT * FROM queue WHERE fence=? AND state<>'completed' ORDER BY sequence ASC")
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, fence.encoded) == SQLITE_OK else { throw lastError() }
            var result: [QueuedMutation] = []
            while sqlite3_step(statement) == SQLITE_ROW { result.append(try mutation(statement)) }
            return result
        }
    }

    public func fencedEntries() async throws -> [QueuedMutation] {
        try await asyncOperation { [self] in
            let statement = try prepare("SELECT * FROM queue WHERE state='fenced' ORDER BY sequence ASC")
            defer { sqlite3_finalize(statement) }
            var result: [QueuedMutation] = []
            while sqlite3_step(statement) == SQLITE_ROW { result.append(try mutation(statement)) }
            return result
        }
    }

    public func claim(fence: IdentityFence, now: Date) async throws -> QueuedMutation? {
        try await asyncOperation { [self] in
            try transaction {
                let statement = try prepare("SELECT * FROM queue WHERE fence=? AND state<>'completed' ORDER BY sequence ASC LIMIT 1")
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, fence.encoded) == SQLITE_OK, sqlite3_step(statement) == SQLITE_ROW else { return nil }
                var mutation = try self.mutation(statement)
                if mutation.state == .sending, let lease = mutation.leaseUntil, lease <= now {
                    mutation.state = .pending
                    mutation.leaseUntil = nil
                }
                guard mutation.state == .pending, mutation.nextAttemptAt <= now else { return nil }
                let update = try prepare("""
                    UPDATE queue SET state='sending', lease_until=?
                    WHERE id=? AND fence=? AND state IN ('pending','sending')
                      AND (state='pending' OR lease_until IS NULL OR lease_until<=?)
                    """)
                defer { sqlite3_finalize(update) }
                let lease = now.addingTimeInterval(30)
                guard bind(update, 1, lease) == SQLITE_OK,
                      bind(update, 2, mutation.id.uuidString) == SQLITE_OK,
                      bind(update, 3, fence.encoded) == SQLITE_OK,
                      bind(update, 4, now) == SQLITE_OK,
                      sqlite3_step(update) == SQLITE_DONE, sqlite3_changes(connection) == 1 else { throw lastError() }
                mutation.state = .sending
                mutation.leaseUntil = lease
                return mutation
            }
        }
    }

    public func acknowledge(id: UUID, fence: IdentityFence, response: APIHTTPResult, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let lookup = try prepare("SELECT * FROM queue WHERE id=? AND fence=?")
                defer { sqlite3_finalize(lookup) }
                guard bind(lookup, 1, id.uuidString) == SQLITE_OK, bind(lookup, 2, fence.encoded) == SQLITE_OK,
                      sqlite3_step(lookup) == SQLITE_ROW else { throw DatabaseError.rowNotFound }
                let current = try mutation(lookup)
                try requireID(id, current)
                guard current.state != .completed else { return }
                let statement = try prepare("""
                    UPDATE queue SET state='completed', acknowledgement_json=?, completed_at=?, lease_until=NULL,last_error=NULL
                    WHERE id=? AND fence=? AND state='sending'
                    """)
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, String(data: response.data, encoding: .utf8) ?? "") == SQLITE_OK,
                      bind(statement, 2, now) == SQLITE_OK,
                      bind(statement, 3, id.uuidString) == SQLITE_OK,
                      bind(statement, 4, fence.encoded) == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    public func retry(id: UUID, fence: IdentityFence, message: String, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let lookup = try prepare("SELECT attempts FROM queue WHERE id=? AND fence=? AND state<>'completed'")
                defer { sqlite3_finalize(lookup) }
                guard bind(lookup, 1, id.uuidString) == SQLITE_OK, bind(lookup, 2, fence.encoded) == SQLITE_OK,
                      sqlite3_step(lookup) == SQLITE_ROW else { throw DatabaseError.rowNotFound }
                let nextAttempts = Int(sqlite3_column_int(lookup, 0)) + 1
                let statement = try prepare("""
                    UPDATE queue SET attempts=attempts+1,next_attempt_at=?,state='pending',lease_until=NULL,last_error=?
                    WHERE id=? AND fence=? AND state<>'completed' AND state<>'failed'
                    """)
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, now.addingTimeInterval(retryPolicy.delay(attempts: nextAttempts))) == SQLITE_OK,
                      bind(statement, 2, String(message.prefix(1000))) == SQLITE_OK,
                      bind(statement, 3, id.uuidString) == SQLITE_OK,
                      bind(statement, 4, fence.encoded) == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    public func fail(id: UUID, fence: IdentityFence, status: Int?, message: String, now: Date) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let statement = try prepare("""
                    UPDATE queue SET state='failed',lease_until=NULL,last_http_status=?,last_error=?
                    WHERE id=? AND fence=? AND state<>'completed'
                    """)
                defer { sqlite3_finalize(statement) }
                if let status { _ = bind(statement, 1, status) } else { sqlite3_bind_null(statement, 1) }
                guard bind(statement, 2, String(message.prefix(1000))) == SQLITE_OK,
                      bind(statement, 3, id.uuidString) == SQLITE_OK,
                      bind(statement, 4, fence.encoded) == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    public func discard(id: UUID, fence: IdentityFence?, enrollment: RelayEnrollment?) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let lookup: OpaquePointer
                if fence != nil {
                    lookup = try prepare("SELECT * FROM queue WHERE id=? AND fence=?")
                } else {
                    // A stale fenced-list snapshot must not remove a row that is active again.
                    lookup = try prepare("SELECT * FROM queue WHERE id=? AND state='fenced'")
                }
                defer { sqlite3_finalize(lookup) }
                guard bind(lookup, 1, id.uuidString) == SQLITE_OK else { throw lastError() }
                if let fence { guard bind(lookup, 2, fence.encoded) == SQLITE_OK else { throw lastError() } }
                guard sqlite3_step(lookup) == SQLITE_ROW else { return }
                let current = try mutation(lookup)
                guard current.state != .sending else { return }
                _ = try RelayValidation.identifierValue(current.idempotencyKey, "idempotency_key")

                // An unacknowledged local journal may already be remote if the process crashed
                // after upload. Verify every such journal before removing durable queue evidence.
                let journals = try prepare("""
                    SELECT j.sequence,j.journal_id,j.remote_path,j.wrapper
                    FROM relay_journals j LEFT JOIN relay_ack_history a
                      ON a.fence=j.fence AND a.journal_id=j.journal_id
                    WHERE j.fence=? AND a.journal_id IS NULL ORDER BY j.sequence ASC
                    """)
                defer { sqlite3_finalize(journals) }
                guard bind(journals, 1, current.fence.encoded) == SQLITE_OK else { throw lastError() }
                while true {
                    let status = sqlite3_step(journals)
                    guard status == SQLITE_ROW || status == SQLITE_DONE else { throw lastError() }
                    if status == SQLITE_DONE { break }
                    guard let enrollment, enrollment.userID == String(current.fence.userID) else {
                        throw RelayError.integrity("relay journal state is unavailable; the queued change was not discarded",
                                                   code: "relay_state_unavailable")
                    }
                    let wrapper: RelayJournalWrapper
                    do {
                        wrapper = try RelayJournalWrapper.decode(
                            journalWrapperData(journals, 3), expectedPath: text(journals, 2), secret: enrollment.uploadSecret,
                            deviceID: enrollment.deviceID, userID: enrollment.userID, keyID: enrollment.keyID,
                            revocation: try RevocationState(revoked: false, revocationVersion: 0), now: enrollment.issuedAt)
                    } catch {
                        throw RelayError.integrity("relay journal state is unavailable; the queued change was not discarded",
                                                   code: "relay_state_unavailable")
                    }
                    guard sqlite3_column_int64(journals, 0) == wrapper.journal.sequence,
                          text(journals, 1) == wrapper.journal.journalID else {
                        throw RelayError.integrity("relay journal storage binding is unavailable; the queued change was not discarded",
                                                   code: "relay_state_unavailable")
                    }
                    if wrapper.journal.entries.contains(where: { $0.idempotencyKey == current.idempotencyKey }) {
                        throw RelayError.conflict("this change may already be remote; wait for a verified relay acknowledgement",
                                                  code: "relay_journal_locked")
                    }
                }

                let statement = try prepare("DELETE FROM queue WHERE id=? AND fence=? AND state<>'sending'")
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, current.id.uuidString) == SQLITE_OK,
                      bind(statement, 2, current.fence.encoded) == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE, changeCount() == 1 else { throw lastError() }
            }
        }
    }

    public func putSnapshot(scope: String, fence: IdentityFence, data: Data, now: Date = Date()) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let statement = try prepare("""
                    INSERT INTO snapshots(scope,fence,updated_at,body_json) VALUES(?,?,?,?)
                    ON CONFLICT(scope,fence) DO UPDATE SET updated_at=excluded.updated_at,body_json=excluded.body_json
                    """)
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, scope) == SQLITE_OK, bind(statement, 2, fence.encoded) == SQLITE_OK,
                      bind(statement, 3, now) == SQLITE_OK,
                      bind(statement, 4, String(data: data, encoding: .utf8) ?? "") == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    public func snapshot(scope: String, fence: IdentityFence) async throws -> (data: Data, updatedAt: Date)? {
        try await asyncOperation { [self] in
            let statement = try prepare("SELECT body_json,updated_at FROM snapshots WHERE scope=? AND fence=?")
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, scope) == SQLITE_OK, bind(statement, 2, fence.encoded) == SQLITE_OK,
                  sqlite3_step(statement) == SQLITE_ROW else { return nil }
            return (Data(text(statement, 0).utf8), Date(timeIntervalSince1970: sqlite3_column_double(statement, 1)))
        }
    }

    public func putMetadata(key: String, fence: IdentityFence, data: Data) async throws {
        try await asyncOperation { [self] in
            try transaction {
                let statement = try prepare("""
                    INSERT INTO metadata(key,fence,updated_at,value_json) VALUES(?,?,?,?)
                    ON CONFLICT(key,fence) DO UPDATE SET updated_at=excluded.updated_at,value_json=excluded.value_json
                    """)
                defer { sqlite3_finalize(statement) }
                guard bind(statement, 1, key) == SQLITE_OK, bind(statement, 2, fence.encoded) == SQLITE_OK,
                      bind(statement, 3, Date()) == SQLITE_OK,
                      bind(statement, 4, String(data: data, encoding: .utf8) ?? "") == SQLITE_OK,
                      sqlite3_step(statement) == SQLITE_DONE else { throw lastError() }
            }
        }
    }

    public func metadata(key: String, fence: IdentityFence) async throws -> Data? {
        try await asyncOperation { [self] in
            let statement = try prepare("SELECT value_json FROM metadata WHERE key=? AND fence=?")
            defer { sqlite3_finalize(statement) }
            guard bind(statement, 1, key) == SQLITE_OK, bind(statement, 2, fence.encoded) == SQLITE_OK,
                  sqlite3_step(statement) == SQLITE_ROW else { return nil }
            return Data(text(statement, 0).utf8)
        }
    }

    func bind(_ statement: OpaquePointer, _ index: Int32, _ value: Data) -> Int32 {
        guard !value.isEmpty else { return sqlite3_bind_zeroblob(statement, index, 0) }
        return value.withUnsafeBytes { pointer in
            sqlite3_bind_blob(statement, index, pointer.baseAddress?.assumingMemoryBound(to: UInt8.self), Int32(value.count), sqliteTransient)
        }
    }

    func changeCount() -> Int32 { sqlite3_changes(connection) }

    func asyncOperation<T>(_ work: @escaping () throws -> T) async throws -> T {
        try await withCheckedThrowingContinuation { continuation in
            serial.async {
                do { continuation.resume(returning: try work()) }
                catch { continuation.resume(throwing: error) }
            }
        }
    }
}
