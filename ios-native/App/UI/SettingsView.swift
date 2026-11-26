import SwiftUI
import UIKit

struct SettingsView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var sessions: SessionManager
    @ObservedObject var replay: ReplayController
    @ObservedObject var relay: OneDriveRelayController
    @State private var confirmSignOut = false
    @State private var signingOut = false

    private var language: AppLanguage { preferences.language }

    var body: some View {
        Form {
            Section(L10n.string("settings.appearance", language: language)) {
                Picker(L10n.string("settings.appearance", language: language), selection: appearanceBinding) {
                    Text(L10n.string("settings.system", language: language)).tag(AppAppearance.system.rawValue)
                    Text(L10n.string("settings.light", language: language)).tag(AppAppearance.light.rawValue)
                    Text(L10n.string("settings.dark", language: language)).tag(AppAppearance.dark.rawValue)
                }
                Picker(L10n.string("settings.language", language: language), selection: languageBinding) {
                    ForEach(AppLanguage.allCases) { item in Text(item.displayName).tag(item.rawValue) }
                }
            }
            if let session = sessions.session {
                Section(L10n.string("settings.session", language: language)) {
                    LabeledContent(L10n.string("common.name", language: language), value: session.user.displayName)
                    LabeledContent(L10n.string("common.username", language: language), value: session.user.username)
                    LabeledContent(L10n.string("common.role", language: language), value: session.user.role)
                    LabeledContent(L10n.string("common.server", language: language), value: ServerOrigin(session.origin)?.host ?? session.origin)
                    NavigationLink { ChangePasswordView(sessions: sessions) } label: {
                        Label(L10n.string("login.change_password", language: language), systemImage: "key")
                    }
                    Button(L10n.string("settings.signout", language: language), role: .destructive) {
                        confirmSignOut = true
                    }
                    .disabled(signingOut)
                    if signingOut { ProgressView() }
                }
            }
            if let session = sessions.session {
                Section {
                    LabeledContent(L10n.string("settings.relay.account", language: language),
                                   value: relay.connection.identity?.email ?? L10n.string("settings.relay.not_connected", language: language))
                    if !relay.connection.hasRefreshToken {
                        TextField(L10n.string("settings.relay.client_id", language: language), text: $relay.clientID)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        Button(L10n.string("settings.relay.connect", language: language)) { Task { await relay.connect() } }
                            .disabled(relay.busy || relay.clientID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                    if let url = relay.challengeURL, let code = relay.challengeCode, let destination = URL(string: url) {
                        LabeledContent(L10n.string("settings.relay.device_code", language: language), value: code)
                        Link(L10n.string("settings.relay.open_verification", language: language), destination: destination)
                    }
                    if relay.enrolled {
                        LabeledContent(L10n.string("settings.relay.device", language: language), value: relay.deviceID)
                        if let revision = relay.revision {
                            LabeledContent(L10n.string("settings.relay.verified_revision", language: language), value: String(revision))
                        }
                        Button(L10n.string("settings.relay.sync", language: language)) { Task { await relay.syncNow() } }
                            .disabled(relay.busy)
                        Button(L10n.string("settings.relay.reenroll", language: language)) { Task { await relay.enroll() } }
                            .disabled(relay.busy)
                        if session.user.isAdmin {
                            Button(L10n.string("settings.relay.rotate_ack_key", language: language)) { Task { await relay.rotateACKKey() } }
                                .disabled(relay.busy)
                        }
                        Button(L10n.string("settings.relay.disconnect", language: language), role: .destructive) { Task { await relay.disconnect() } }
                            .disabled(relay.busy)
                    } else if relay.connection.hasRefreshToken {
                        Button(L10n.string("settings.relay.enroll", language: language)) { Task { await relay.enroll() } }
                            .disabled(relay.busy)
                    }
                    if relay.busy { ProgressView() }
                    if !relay.message.isEmpty {
                        Text(verbatim: localizedRelayMessage(relay.message)).font(.footnote).foregroundStyle(.secondary)
                    }
                    Text(L10n.string("settings.relay.scope", language: language))
                        .font(.footnote).foregroundStyle(.secondary)
                } header: {
                    Label(L10n.string("settings.relay.title", language: language), systemImage: "internaldrive")
                } footer: {
                    Text(L10n.string("settings.relay.security", language: language))
                }
            }
            Section {
                LabeledContent(L10n.string("settings.version", language: language), value: "13.35 (48)")
                LabeledContent("Bundle ID", value: "com.namastebuddha.ios")
            }
            Section {
                Label(L10n.string("settings.privacy", language: language), systemImage: "lock.shield")
                Text(L10n.string("settings.privacy_detail", language: language))
                    .font(.footnote).foregroundStyle(.secondary)
                Text(verbatim: "LAN HTTP is used only after UDP discovery and explicit trust. Public servers require HTTPS. No certificate validation bypass is used.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            Section {
                Button {
                    if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                } label: { Label(L10n.string("scanner.enable_camera", language: language), systemImage: "camera") }
            }
        }
        .navigationTitle(L10n.string("settings.title", language: language))
        .onAppear { Task { await relay.refreshState() } }
        .confirmationDialog(L10n.string("settings.signout", language: language), isPresented: $confirmSignOut, titleVisibility: .visible) {
            Button(L10n.string("settings.signout", language: language), role: .destructive) {
                signingOut = true
                Task {
                    await sessions.signOut()
                    await replay.refresh()
                    signingOut = false
                }
            }
            Button(L10n.string("common.cancel", language: language), role: .cancel) {}
        } message: {
            Text(L10n.string("outbox.fence_notice", language: language))
        }
    }

    private func localizedRelayMessage(_ message: String) -> String {
        switch message {
        case "OneDrive connected. This device can now enroll with the signed-in ERP user.":
            return L10n.string("settings.relay.message.connected", language: language)
        case "Connect OneDrive before enrollment.":
            return L10n.string("settings.relay.message.connect_before_enroll", language: language)
        case "Device enrolled with separate upload and ACK verification keys.":
            return L10n.string("settings.relay.message.enrolled", language: language)
        case "ACK verification key rotated. The next sync will verify a fresh baseline.":
            return L10n.string("settings.relay.message.ack_key_rotated", language: language)
        case "OneDrive sync disconnected. Verified offline snapshots remain available.":
            return L10n.string("settings.relay.message.disconnected", language: language)
        case "A verified replacement baseline is required; the previous offline snapshot was preserved.":
            return L10n.string("settings.relay.message.rebaseline_required", language: language)
        case "ERP identity changed before enrollment":
            return L10n.string("settings.relay.error.identity_changed_before_enrollment", language: language)
        case "pending relay journals must finish before upload-key re-enrollment":
            return L10n.string("settings.relay.error.pending_journals_before_reenrollment", language: language)
        case "relay enrollment changed during credential update":
            return L10n.string("settings.relay.error.enrollment_changed", language: language)
        case "administrator permission is required":
            return L10n.string("settings.relay.error.admin_required", language: language)
        case "finish pending relay journals before disconnecting":
            return L10n.string("settings.relay.error.pending_journals_before_disconnect", language: language)
        case "identity changed before sync":
            return L10n.string("settings.relay.error.identity_changed_before_sync", language: language)
        case "relay enrollment requires a trusted public HTTPS server":
            return L10n.string("settings.relay.error.https_required", language: language)
        default:
            let baselinePrefix = "Verified baseline "
            let baselineSeparator = " applied; "
            let deltaSuffix = " ordered delta(s) synchronized."
            if message.hasPrefix(baselinePrefix), message.hasSuffix(deltaSuffix) {
                let details = String(message.dropFirst(baselinePrefix.count).dropLast(deltaSuffix.count))
                if let separator = details.range(of: baselineSeparator) {
                    let baseline = String(details[..<separator.lowerBound])
                    let deltas = String(details[separator.upperBound...])
                    return L10n.string("settings.relay.message.baseline_applied", language: language,
                                       parameters: ["baseline": baseline, "deltas": deltas])
                }
            }
            let synchronizedPrefix = "Synchronized "
            let synchronizedSuffix = " ordered delta(s)."
            if message.hasPrefix(synchronizedPrefix), message.hasSuffix(synchronizedSuffix) {
                let deltas = String(message.dropFirst(synchronizedPrefix.count).dropLast(synchronizedSuffix.count))
                return L10n.string("settings.relay.message.deltas_synchronized", language: language,
                                   parameters: ["deltas": deltas])
            }
            return message
        }
    }

    private var appearanceBinding: Binding<String> {
        Binding(get: { preferences.appearanceRaw }, set: { preferences.appearanceRaw = $0 })
    }

    private var languageBinding: Binding<String> {
        Binding(get: { preferences.languageRaw }, set: { preferences.languageRaw = $0 })
    }
}
