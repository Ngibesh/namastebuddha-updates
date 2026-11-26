import Foundation
import SwiftUI

@MainActor
public final class AppModel: ObservableObject {
    @Published public private(set) var ready = false
    @Published public private(set) var startupError: String?
    @Published public private(set) var discovery = ServerDiscoveryManager()
    public private(set) var database: ERPDatabase?
    public private(set) var sessions: SessionManager?
    public private(set) var repository: ERPRepository?
    public private(set) var replay: ReplayController?
    public private(set) var relay: OneDriveRelayController?

    public init() {}

    public func start() async {
        guard !ready, database == nil else { return }
        do {
            let database = try ERPDatabase()
            let sessions = SessionManager(database: database)
            let repository = ERPRepository(database: database, sessionManager: sessions)
            let replay = ReplayController(database: database, sessionManager: sessions)
            let relay = OneDriveRelayController(database: database, sessions: sessions)
            replay.syncInbound = { [weak self] in await self?.relay?.syncNow() }
            self.database = database
            self.sessions = sessions
            self.repository = repository
            self.replay = replay
            self.relay = relay
            ready = true
            await sessions.restore()
            await repository.loadOpenAPI()
            await repository.refreshVisible()
            await replay.refresh()
            await relay.refreshState()
            await relay.syncNow()
            if discovery.selectedOrigin == nil { Task { await discovery.discover() } }
        } catch {
            startupError = error.localizedDescription
        }
    }

    public func dataChanged() async {
        await repository?.refreshVisible()
        await replay?.refresh()
    }

    public func relayDataChanged() async {
        await repository?.reloadRelaySnapshots()
        await replay?.refresh()
    }

    public func sessionChanged() async {
        repository?.resetForIdentityChange()
        await relay?.refreshState()
        await repository?.loadOpenAPI()
        await repository?.refreshVisible()
        await replay?.refresh()
    }
}
