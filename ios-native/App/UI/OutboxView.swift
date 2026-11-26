import SwiftUI

struct OutboxView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var replay: ReplayController
    @State private var pendingDiscard: QueuedMutation?

    private var language: AppLanguage { preferences.language }

    var body: some View {
        List {
            Section {
                Button {
                    Task { await replay.replayForeground() }
                } label: {
                    Label(L10n.string("outbox.replay", language: language), systemImage: "arrow.triangle.2.circlepath")
                }
                .disabled(replay.replaying || replay.entries.isEmpty)
                if replay.replaying { ProgressView() }
            }
            if let code = replay.discardErrorCode {
                Section {
                    Text(L10n.string(code == "relay_journal_locked" ? "outbox.discard_locked" : "outbox.discard_failed",
                                     language: language))
                        .font(.footnote).foregroundStyle(NativeTheme.warning)
                }
            }
            if !replay.entries.isEmpty {
                Section(L10n.string("common.queued", language: language)) {
                    ForEach(replay.entries) { mutation in mutationRow(mutation) }
                }
            }
            if !replay.fencedEntries.isEmpty {
                Section {
                    Text(L10n.string("outbox.fence_notice", language: language))
                        .font(.footnote).foregroundStyle(.secondary)
                    ForEach(replay.fencedEntries) { mutation in mutationRow(mutation) }
                } header: {
                    Text(L10n.string("outbox.fenced", language: language))
                }
            }
            if replay.entries.isEmpty && replay.fencedEntries.isEmpty {
                NativeEmptyState(L10n.string("outbox.empty", language: language), systemImage: "checkmark.circle")
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle(L10n.string("outbox.title", language: language))
        .refreshable { await replay.refresh() }
        .task { await replay.refresh() }
        .confirmationDialog(L10n.string("outbox.discard", language: language), isPresented: Binding(
            get: { pendingDiscard != nil }, set: { if !$0 { pendingDiscard = nil } }), titleVisibility: .visible) {
            Button(L10n.string("outbox.discard", language: language), role: .destructive) {
                if let mutation = pendingDiscard { Task { await replay.discard(mutation) } }
                pendingDiscard = nil
            }
            Button(L10n.string("common.cancel", language: language), role: .cancel) { pendingDiscard = nil }
        } message: {
            Text(pendingDiscard?.title ?? "")
        }
    }

    @ViewBuilder private func mutationRow(_ mutation: QueuedMutation) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Image(systemName: symbol(mutation.state)).foregroundStyle(color(mutation.state))
                Text(mutation.title).font(.headline)
                Spacer()
                Text(mutation.method).font(.caption2.weight(.bold)).foregroundStyle(.secondary)
            }
            Text(status(mutation.state)).font(.caption).foregroundStyle(color(mutation.state))
            Text(mutation.path).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            Text("\(mutation.createdAt.formatted(date: .abbreviated, time: .shortened)) · \(L10n.string("common.issued_by", language: language)): \(mutation.fence.username)")
                .font(.caption2).foregroundStyle(.secondary)
            if let error = mutation.lastError, !error.isEmpty {
                Text(error).font(.footnote).foregroundStyle(NativeTheme.accent)
            }
            if let status = mutation.lastHTTPStatus {
                Text("HTTP \(status) · \(L10n.string("outbox.replay", language: language)): \(mutation.nextAttemptAt.formatted(date: .abbreviated, time: .shortened))")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            if mutation.state != .sending {
                Button(L10n.string("outbox.discard", language: language), role: .destructive) {
                    pendingDiscard = mutation
                }.font(.footnote)
            }
        }
        .padding(.vertical, 4)
    }

    private func status(_ state: QueueState) -> String {
        switch state {
        case .pending: return L10n.string("outbox.pending", language: language)
        case .sending: return L10n.string("outbox.sending", language: language)
        case .failed: return L10n.string("outbox.failed", language: language)
        case .fenced: return L10n.string("outbox.fenced", language: language)
        case .completed: return L10n.string("common.done", language: language)
        }
    }

    private func symbol(_ state: QueueState) -> String {
        switch state {
        case .pending: return "clock"
        case .sending: return "arrow.triangle.2.circlepath"
        case .failed: return "exclamationmark.triangle.fill"
        case .fenced: return "lock.fill"
        case .completed: return "checkmark.circle.fill"
        }
    }

    private func color(_ state: QueueState) -> Color {
        switch state {
        case .failed: return NativeTheme.accent
        case .fenced: return NativeTheme.warning
        case .completed: return NativeTheme.success
        default: return NativeTheme.navy
        }
    }
}
