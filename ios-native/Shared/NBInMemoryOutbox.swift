import Foundation

public actor InMemoryOutbox: OutboxStore {
    private var mutations: [QueuedMutation] = []
    private var activeFence: IdentityFence?
    private var nextSequence: Int64 = 1
    private let retryPolicy: RetryPolicy

    public init(retryPolicy: RetryPolicy = RetryPolicy()) {
        self.retryPolicy = retryPolicy
    }

    public func activate(fence: IdentityFence, now: Date) async throws {
        for index in mutations.indices where mutations[index].fence != fence && mutations[index].state != .completed {
            mutations[index].state = .fenced
            mutations[index].leaseUntil = nil
        }
        activeFence = fence
    }

    public func enqueue(_ descriptor: MutationDescriptor, fence: IdentityFence, now: Date) async throws -> QueuedMutation {
        guard activeFence == nil || activeFence == fence else { throw MutationError.emptyIdentityFence }
        let body = try JSONEncoder().encode(descriptor.body)
        guard let bodyJSON = String(data: body, encoding: .utf8) else { throw MutationError.unsafeMethod }
        let mutation = QueuedMutation(kind: descriptor.kind, title: descriptor.title, method: descriptor.method,
                                      path: descriptor.path, bodyJSON: bodyJSON, fence: fence,
                                      sequence: nextSequence, createdAt: now)
        nextSequence += 1
        mutations.append(mutation)
        activeFence = fence
        return mutation
    }

    public func entries(fence: IdentityFence) async throws -> [QueuedMutation] {
        mutations.filter { $0.fence == fence && $0.state != .completed }.sorted { $0.sequence < $1.sequence }
    }

    public func fencedEntries() async throws -> [QueuedMutation] {
        mutations.filter { $0.state == .fenced }.sorted { $0.sequence < $1.sequence }
    }

    public func claim(fence: IdentityFence, now: Date) async throws -> QueuedMutation? {
        guard activeFence == fence else { return nil }
        guard let index = mutations.firstIndex(where: { $0.fence == fence && $0.state != .completed }) else { return nil }
        var mutation = mutations[index]
        guard mutation.state == .pending || (mutation.state == .sending && (mutation.leaseUntil ?? now) <= now) else { return nil }
        guard mutation.nextAttemptAt <= now else { return nil }
        mutation.state = .sending
        mutation.leaseUntil = now.addingTimeInterval(30)
        mutations[index] = mutation
        return mutation
    }

    public func acknowledge(id: UUID, fence: IdentityFence, response: APIHTTPResult, now: Date) async throws {
        guard let index = mutations.firstIndex(where: { $0.id == id && $0.fence == fence }) else { return }
        mutations[index].state = .completed
        mutations[index].acknowledgementJSON = String(data: response.data, encoding: .utf8)
        mutations[index].completedAt = now
        mutations[index].leaseUntil = nil
        mutations[index].lastError = nil
    }

    public func retry(id: UUID, fence: IdentityFence, message: String, now: Date) async throws {
        guard let index = mutations.firstIndex(where: { $0.id == id && $0.fence == fence }), mutations[index].state != .completed else { return }
        mutations[index].attempts += 1
        mutations[index].state = .pending
        mutations[index].leaseUntil = nil
        mutations[index].nextAttemptAt = retryPolicy.nextAttempt(attempts: mutations[index].attempts)
        mutations[index].lastError = message
    }

    public func fail(id: UUID, fence: IdentityFence, status: Int?, message: String, now: Date) async throws {
        guard let index = mutations.firstIndex(where: { $0.id == id && $0.fence == fence }), mutations[index].state != .completed else { return }
        mutations[index].state = .failed
        mutations[index].lastHTTPStatus = status
        mutations[index].lastError = message
        mutations[index].leaseUntil = nil
    }

    public func discard(id: UUID, fence: IdentityFence?) async throws {
        guard let index = mutations.firstIndex(where: { $0.id == id && (fence == nil || $0.fence == fence) }),
              mutations[index].state != .sending else { return }
        mutations.remove(at: index)
    }
}
