import Foundation
import XCTest
@testable import NBProtocol

private actor StubTransport: MutationTransport {
    var sentPaths: [String] = []
    var statuses: [Int] = []
    var error: Error?

    func configure(statuses: [Int]) {
        self.statuses = statuses
        self.sentPaths = []
        self.error = nil
    }

    func send(_ mutation: QueuedMutation, token: String) async throws -> APIHTTPResult {
        sentPaths.append(mutation.path)
        if let error { throw error }
        let index = min(sentPaths.count - 1, statuses.count - 1)
        let status = statuses[index]
        let body: [String: JSONValue] = status == 409
            ? ["idempotent_replay": .bool(true)]
            : ["id": .number(Double(sentPaths.count))]
        return APIHTTPResult(status: status, data: try JSONEncoder().encode(body))
    }
}

final class NBOutboxTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)
    private let fence = IdentityFence(origin: "https://erp.example.com", userID: 7, username: "staff")

    private func descriptor(_ path: String, method: String = "POST") throws -> MutationDescriptor {
        try MutationDescriptor(kind: .generic, title: path, method: method, path: path,
                               body: ["name": .string("Test")])
    }

    func testStableUUIDAndFIFOClaim() async throws {
        let store = InMemoryOutbox(retryPolicy: RetryPolicy(now: { self.now }))
        let first = try await store.enqueue(try descriptor("/api/records/expenses"), fence: fence, now: now)
        let second = try await store.enqueue(try descriptor("/api/records/scheduling"), fence: fence, now: now)
        XCTAssertNotEqual(first.idempotencyKey, second.idempotencyKey)
        XCTAssertEqual(UUID(uuidString: first.idempotencyKey)?.uuidString, first.idempotencyKey)
        let claimed = try await store.claim(fence: fence, now: now)
        XCTAssertEqual(claimed?.id, first.id)
        let blocked = try await store.claim(fence: fence, now: now)
        XCTAssertNil(blocked)
    }

    func testDuplicateAcknowledgementCompletesWithoutDuplicateSend() async throws {
        let store = InMemoryOutbox(retryPolicy: RetryPolicy(now: { self.now }))
        let transport = StubTransport()
        await transport.configure(statuses: [409])
        let coordinator = OutboxCoordinator(store: store, transport: transport,
                                            retryPolicy: RetryPolicy(now: { self.now }))
        _ = try await store.enqueue(try descriptor("/api/payments"), fence: fence, now: now)
        let event = await coordinator.replayOne(fence: fence, token: "test-token")
        XCTAssertEqual(event, .acknowledged)
        let nextEvent = await coordinator.replayOne(fence: fence, token: "test-token")
        XCTAssertEqual(nextEvent, .idle)
        let paths = await transport.sentPaths
        XCTAssertEqual(paths, ["/api/payments"])
        let remaining = try await store.entries(fence: fence)
        XCTAssertTrue(remaining.isEmpty)
    }

    func testDurable4xxIsVisibleAndBlocksLaterFIFOItem() async throws {
        let store = InMemoryOutbox(retryPolicy: RetryPolicy(now: { self.now }))
        let first = try await store.enqueue(try descriptor("/api/students"), fence: fence, now: now)
        _ = try await store.enqueue(try descriptor("/api/payments"), fence: fence, now: now)
        _ = try await store.claim(fence: fence, now: now)
        try await store.fail(id: first.id, fence: fence, status: 400, message: "Invalid phone", now: now)
        let entries = try await store.entries(fence: fence)
        XCTAssertEqual(entries.first?.state, .failed)
        XCTAssertEqual(entries.first?.lastHTTPStatus, 400)
        let blocked = try await store.claim(fence: fence, now: now.addingTimeInterval(1_000))
        XCTAssertNil(blocked)
    }

    func testIdentityChangeFencesOldQueue() async throws {
        let store = InMemoryOutbox(retryPolicy: RetryPolicy(now: { self.now }))
        let old = try await store.enqueue(try descriptor("/api/payments"), fence: fence, now: now)
        let newFence = IdentityFence(origin: fence.origin, userID: 8, username: "admin")
        try await store.activate(fence: newFence, now: now)
        let currentEntries = try await store.entries(fence: newFence)
        let fenced = try await store.fencedEntries()
        let oldClaim = try await store.claim(fence: fence, now: now)
        XCTAssertEqual(currentEntries.count, 0)
        XCTAssertEqual(fenced.first?.id, old.id)
        XCTAssertNil(oldClaim)
    }

    func testRetryBackoffIsBoundedAndDoesNotRegenerateKey() async throws {
        let policy = RetryPolicy(now: { self.now })
        XCTAssertEqual(policy.delay(attempts: 1), 1)
        XCTAssertEqual(policy.delay(attempts: 2), 2)
        XCTAssertEqual(policy.delay(attempts: 3), 4)
        XCTAssertEqual(policy.delay(attempts: 100), 300)

        let store = InMemoryOutbox(retryPolicy: policy)
        let mutation = try await store.enqueue(try descriptor("/api/payments"), fence: fence, now: now)
        let key = mutation.idempotencyKey
        _ = try await store.claim(fence: fence, now: now)
        try await store.retry(id: mutation.id, fence: fence, message: "Offline", now: now)
        let entries = try await store.entries(fence: fence)
        XCTAssertEqual(entries.first?.idempotencyKey, key)
        XCTAssertEqual(entries.first?.attempts, 1)
        let backedOff = try await store.claim(fence: fence, now: now.addingTimeInterval(0.5))
        let due = try await store.claim(fence: fence, now: now.addingTimeInterval(1.5))
        XCTAssertNil(backedOff)
        XCTAssertNotNil(due)
    }

    func testCourseDeleteUsesTombstoneRouteWithSerializableEmptyBody() throws {
        let descriptor = try MutationDescriptor(kind: .course, title: "Delete package",
                                                method: "DELETE", path: "/api/courses/42", body: [:])
        XCTAssertEqual(descriptor.method, "DELETE")
        XCTAssertEqual(descriptor.path, "/api/courses/42")
        XCTAssertEqual(descriptor.body, [:])
        XCTAssertNotNil(descriptor.bodyData)
        switch ReplayClassifier.classify(APIHTTPResult(status: 200), method: "DELETE") {
        case .acknowledged: break
        default: XCTFail("A successful tombstone DELETE must be acknowledged")
        }
    }

    func testResponseClassifierTreatsOnlyExplicitDuplicatesAsAcknowledged() throws {
        let conflict = APIHTTPResult(status: 409, data: Data("{\"detail\":\"Admission number already exists\"}".utf8))
        XCTAssertEqual(ReplayClassifier.classify(conflict, method: "POST"), .failed)
        let replay = APIHTTPResult(status: 409, data: Data("{\"idempotent_replay\":true}".utf8))
        XCTAssertEqual(ReplayClassifier.classify(replay, method: "POST"), .acknowledged)
        let unauthorized = APIHTTPResult(status: 401, data: Data("{\"detail\":\"Session expired\"}".utf8))
        XCTAssertEqual(ReplayClassifier.classify(unauthorized, method: "POST"), .authenticationExpired)
    }
}
