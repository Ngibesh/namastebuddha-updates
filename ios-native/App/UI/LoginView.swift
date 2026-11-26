import SwiftUI

struct LoginView: View {
    @EnvironmentObject private var preferences: Preferences
    @Environment(\.colorScheme) private var colorScheme
    @ObservedObject var discovery: ServerDiscoveryManager
    @ObservedObject var sessions: SessionManager
    @State private var username = ""
    @State private var password = ""

    private var language: AppLanguage { preferences.language }

    var body: some View {
        NavigationStack {
            ZStack {
                NativeTheme.background(colorScheme).ignoresSafeArea()
                Circle().fill(NativeTheme.accent.opacity(0.13)).frame(width: 320).offset(x: -170, y: -280)
                Circle().fill(NativeTheme.gold.opacity(0.13)).frame(width: 260).offset(x: 170, y: 280)
                ScrollView {
                    VStack(spacing: 24) {
                        brand
                        NativeCard {
                            VStack(alignment: .leading, spacing: 16) {
                                LocalizedText("login.title").font(.title2.bold())
                                LocalizedText("login.subtitle").font(.caption).foregroundStyle(.secondary)
                                LabeledContent(L10n.string("login.username", language: language)) {
                                    TextField(L10n.string("login.username", language: language), text: $username)
                                        .textContentType(.username)
                                        .autocorrectionDisabled()
                                        .textInputAutocapitalization(.never)
                                }
                                LabeledContent(L10n.string("login.password", language: language)) {
                                    SecureField(L10n.string("login.password", language: language), text: $password)
                                        .textContentType(.password)
                                        .submitLabel(.go)
                                }
                                Button {
                                    Task { await signIn() }
                                } label: {
                                    HStack {
                                        if sessions.busy { ProgressView() }
                                        LocalizedText("login.submit")
                                    }
                                    .frame(maxWidth: .infinity)
                                }
                                .buttonStyle(.borderedProminent)
                                .disabled(sessions.busy || username.isEmpty || password.isEmpty || discovery.selectedOrigin == nil)
                            }
                        }
                        serverDiscoveryCard
                        if !sessions.message.isEmpty {
                            Text(sessions.message)
                                .font(.footnote)
                                .foregroundStyle(NativeTheme.accent)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    .padding(20)
                }
            }
            .navigationBarHidden(true)
            .task { if discovery.servers.isEmpty { await discovery.discover() } }
        }
    }

    private var brand: some View {
        VStack(spacing: 12) {
            Image(systemName: "steeringwheel")
                .font(.system(size: 46, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 92, height: 92)
                .background(LinearGradient(colors: [NativeTheme.accent, Color(hex: 0x8D0F14)], startPoint: .topLeading, endPoint: .bottomTrailing))
                .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
                .shadow(color: NativeTheme.accent.opacity(0.3), radius: 18, y: 10)
            LocalizedText("app.name").font(.largeTitle.bold())
            LocalizedText("app.tagline").font(.subheadline).foregroundStyle(.secondary)
        }
        .padding(.top, 24)
    }

    private var serverDiscoveryCard: some View {
        NativeCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Image(systemName: "antenna.radiowaves.left.and.right").foregroundStyle(NativeTheme.accent)
                    LocalizedText("common.server").font(.headline)
                    Spacer()
                    if discovery.scanning { ProgressView().controlSize(.small) }
                }
                LocalizedText("login.server_discovery").font(.caption).foregroundStyle(.secondary)
                if let selected = discovery.selectedOrigin {
                    Label(selected, systemImage: "lock.fill")
                        .font(.caption)
                        .textSelection(.enabled)
                } else {
                    LocalizedText("login.no_server").font(.caption).foregroundStyle(.secondary)
                }
                ForEach(discovery.servers) { server in
                    HStack(spacing: 12) {
                        Image(systemName: server.isEncrypted ? "lock.fill" : "wifi")
                            .foregroundStyle(server.isEncrypted ? NativeTheme.success : NativeTheme.warning)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(server.origin).font(.caption.weight(.semibold)).lineLimit(1)
                            Text(server.source.rawValue).font(.caption2).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if server.decision == .requiresLANConfirmation {
                            Button(L10n.string("login.trust_lan", language: language)) { discovery.confirmLAN(server) }
                                .buttonStyle(.bordered)
                                .font(.caption)
                        } else if discovery.selectedOrigin != server.origin {
                            Button(L10n.string("common.done", language: language)) { discovery.select(server) }
                                .buttonStyle(.borderless)
                                .font(.caption)
                        }
                    }
                    .padding(.vertical, 4)
                }
                if discovery.servers.contains(where: { !$0.isEncrypted }) {
                    LocalizedText("login.local_warning")
                        .font(.caption)
                        .foregroundStyle(NativeTheme.warning)
                }
                Button {
                    Task { await discovery.discover() }
                } label: {
                    Label(L10n.string("login.discover", language: language), systemImage: "arrow.clockwise")
                }
                .buttonStyle(.bordered)
                .disabled(discovery.scanning)
            }
        }
    }

    private func signIn() async {
        guard let origin = discovery.selectedOrigin else { return }
        if await sessions.signIn(origin: origin, username: username, password: password) {
            password = ""
            username = ""
        }
    }
}

struct ChangePasswordView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var sessions: SessionManager
    @Environment(\.dismiss) private var dismiss
    @State private var current = ""
    @State private var newPassword = ""
    @State private var confirmation = ""

    private var language: AppLanguage { preferences.language }

    var body: some View {
        NavigationStack {
            Form {
                Section(L10n.string("login.change_password", language: language)) {
                    SecureField(L10n.string("login.current_password", language: language), text: $current)
                    SecureField(L10n.string("login.new_password", language: language), text: $newPassword)
                    SecureField(L10n.string("login.confirm_password", language: language), text: $confirmation)
                }
                if !sessions.message.isEmpty {
                    Section { Text(sessions.message).foregroundStyle(NativeTheme.accent) }
                }
                Section {
                    Button(L10n.string("common.save", language: language)) {
                        Task {
                            if await sessions.changePassword(current: current, new: newPassword, confirmation: confirmation) { dismiss() }
                        }
                    }
                    .disabled(sessions.busy || current.isEmpty || newPassword.isEmpty)
                }
            }
            .navigationTitle(L10n.string("login.change_password", language: language))
        }
    }
}
