import SwiftUI

struct RootView: View {
    @EnvironmentObject private var model: AppModel
    @EnvironmentObject private var preferences: Preferences
    @Environment(\.colorScheme) private var colorScheme
    @State private var pendingReceipt: IdentifiedURL?

    var body: some View {
        Group {
            if let error = model.startupError {
                VStack(spacing: 14) {
                    Image(systemName: "exclamationmark.triangle").font(.largeTitle).foregroundStyle(NativeTheme.accent)
                    LocalizedText("app.name").font(.title2.bold())
                    Text(error).font(.footnote).foregroundStyle(.secondary)
                }
                .padding(32)
            } else if !model.ready {
                ZStack {
                    NativeTheme.background(colorScheme).ignoresSafeArea()
                    ProgressView(L10n.string("common.loading", language: preferences.language))
                }
            } else if let sessions = model.sessions, let repository = model.repository, let replay = model.replay,
                      let relay = model.relay {
                if let session = sessions.session {
                    if session.user.mustChangePassword {
                        ChangePasswordView(sessions: sessions)
                    } else {
                        MainShell(sessions: sessions, repository: repository, replay: replay,
                                  relay: relay, discovery: model.discovery)
                    }
                } else {
                    LoginView(discovery: model.discovery, sessions: sessions)
                }
            }
        }
        .onOpenURL { url in
            handle(url)
        }
        .onChange(of: model.sessions?.session?.fence) { _ in
            Task { await model.sessionChanged() }
        }
        .onReceive(NotificationCenter.default.publisher(for: .erpRelayDataChanged)) { _ in
            Task { await model.relayDataChanged() }
        }
        .sheet(item: $pendingReceipt) { item in
            NavigationStack {
                if let repository = model.repository {
                    ReceiptDetailView(url: item.url, repository: repository)
                }
            }
        }
    }

    private func handle(_ url: URL) {
        guard let session = model.sessions?.session else {
            Task { _ = await model.discovery.openConnectDeepLink(url) }
            return
        }
        let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
        if let validated = ReceiptLinkValidator(allowedERPOrigin: session.origin,
                                                confirmedLANOrigins: confirmed).validateDeepLink(url) {
            pendingReceipt = IdentifiedURL(url: validated)
        }
    }
}
