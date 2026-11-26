import BackgroundTasks
import Foundation
import SwiftUI

public struct LiveMutationTransport: MutationTransport {
    private let client = SecureAPIClient.shared

    public init() {}

    public func send(_ mutation: QueuedMutation, token: String) async throws -> APIHTTPResult {
        guard let body = mutation.bodyData else { throw MutationTransportError.invalidResponse }
        return try await client.raw(origin: mutation.fence.origin, path: mutation.path,
                                    method: mutation.method, token: token,
                                    idempotencyKey: mutation.idempotencyKey, body: body)
    }
}

@MainActor
public final class ReplayController: ObservableObject {
    @Published public private(set) var entries: [QueuedMutation] = []
    @Published public private(set) var fencedEntries: [QueuedMutation] = []
    @Published public private(set) var replaying = false
    @Published public private(set) var discardErrorCode: String?
    @Published public var lastEvent: ReplayEvent?

    private let database: ERPDatabase
    private let keychain = OneDriveKeychainStore.shared
    private let sessionManager: SessionManager
    private var retryTimer: Timer?
    public var syncInbound: (() async -> Void)?

    public init(database: ERPDatabase, sessionManager: SessionManager) {
        self.database = database
        self.sessionManager = sessionManager
        retryTimer = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                await self.replayForeground(maxCount: 5)
                await self.syncInbound?()
            }
        }
    }

    deinit { retryTimer?.invalidate() }

    public var issuedByForCurrentSession: String {
        sessionManager.session?.user.displayName ?? ""
    }

    public func refresh() async {
        guard let session = sessionManager.session else {
            entries = []
            fencedEntries = (try? await database.fencedEntries()) ?? []
            return
        }
        entries = (try? await database.entries(fence: session.fence)) ?? []
        fencedEntries = (try? await database.fencedEntries()) ?? []
    }

    @discardableResult
    public func enqueue(_ descriptor: MutationDescriptor) async throws -> QueuedMutation {
        guard let session = sessionManager.session else { throw MutationError.emptyIdentityFence }
        let mutation = try await database.enqueue(descriptor, fence: session.fence, now: Date())
        await refresh()
        Task { await replayForeground() }
        return mutation
    }

    public func replayForeground(maxCount: Int = 25) async {
        guard !replaying, let session = sessionManager.session else { return }
        replaying = true
        defer {
            replaying = false
            Task { await refresh() }
        }
        let coordinator = OutboxCoordinator(store: database, transport: RoutedMutationTransport(database: database))
        for _ in 0..<maxCount {
            let event = await coordinator.replayOne(fence: session.fence, token: session.token)
            lastEvent = event
            if event == .acknowledged {
                NotificationCenter.default.post(name: .erpDataChanged, object: nil)
            }
            if event == .authenticationExpired {
                await sessionManager.signOutLocal()
                return
            }
            if event == .idle || event == .durableFailure || event == .retryScheduled { return }
        }
    }

    public func discard(_ mutation: QueuedMutation) async {
        discardErrorCode = nil
        let fence = mutation.state == .fenced ? nil : sessionManager.session?.fence
        let database = self.database
        let keychain = self.keychain
        do {
            try await RelayCredentialLock.shared.withLock {
                let enrollment = try? keychain.enrollment(mutation.fence)
                try await database.discard(id: mutation.id, fence: fence, enrollment: enrollment)
            }
        } catch let error as RelayError {
            discardErrorCode = error.code
        } catch {
            discardErrorCode = "discard_failed"
        }
        await refresh()
    }
}

public extension Notification.Name {
    static let erpDataChanged = Notification.Name("com.namastebuddha.ios.dataChanged")
    static let erpRelayDataChanged = Notification.Name("com.namastebuddha.ios.relayDataChanged")
}

public enum BackgroundReplayRegistrar {
    private static var registered = false
    public static let taskIdentifier = "com.namastebuddha.ios.replay"

    public static func register() {
        guard !registered else { return }
        registered = true
        BGTaskScheduler.shared.register(forTaskWithIdentifier: taskIdentifier, using: nil) { task in
            Task { await BackgroundReplayRunner.run(task: task) }
        }
    }

    public static func schedule() {
        let request = BGProcessingTaskRequest(identifier: taskIdentifier)
        request.earliestBeginDate = Date().addingTimeInterval(15 * 60)
        request.requiresNetworkConnectivity = true
        request.requiresExternalPower = false
        do { try BGTaskScheduler.shared.submit(request) }
        catch { /* iOS may defer or disallow scheduling; foreground replay remains available. */ }
    }
}

private enum BackgroundReplayRunner {
    static func run(task: BGTask) async {
        var succeeded = false
        defer {
            task.expirationHandler = nil
            task.setTaskCompleted(success: succeeded)
            BackgroundReplayRegistrar.schedule()
        }
        task.expirationHandler = { task.cancel() }
        guard let session = try? KeychainSessionStore.shared.read(),
              let database = try? ERPDatabase() else { return }
        let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
        SecureAPIClient.shared.updateConfirmedLANOrigins(confirmed)
        guard OriginPolicy(confirmedLANOrigins: confirmed).permits(session.origin) else { return }
        try? await database.activate(fence: session.fence, now: Date())
        let coordinator = OutboxCoordinator(store: database, transport: RoutedMutationTransport(database: database))
        let deadline = Date().addingTimeInterval(20 * 60)
        var outboxIdle = false
        while !task.isCancelled && Date() < deadline {
            let event = await coordinator.replayOne(fence: session.fence, token: session.token)
            if event == .idle { outboxIdle = true; break }
            if event == .durableFailure || event == .retryScheduled || event == .authenticationExpired { return }
        }
        guard outboxIdle, !task.isCancelled,
              let enrollment = try? OneDriveKeychainStore.shared.enrollment(session.fence),
              let state = await OneDriveTokenManager.shared.connectionState(fence: session.fence),
              state.hasRefreshToken else { return }
        _ = enrollment
        do {
            let files = GraphRelayTransport(fence: session.fence)
            _ = try await RelayInboundSynchronizer(database: database, files: files).sync(session: session)
            succeeded = true
        } catch { return }
    }
}
