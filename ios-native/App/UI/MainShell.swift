import SwiftUI

private struct NavigationGroup: Identifiable {
    let key: String
    let sections: [ERPSection]
    var id: String { key }
}

struct MainShell: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var sessions: SessionManager
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    @ObservedObject var relay: OneDriveRelayController
    @ObservedObject var discovery: ServerDiscoveryManager

    private var groups: [NavigationGroup] {
        ERPSection.navigationGroups.map { NavigationGroup(key: $0.key, sections: $0.sections) }
    }

    private var language: AppLanguage { preferences.language }
    private var visibleSections: [ERPSection] {
        guard let user = sessions.session?.user else { return [] }
        return ERPSection.allCases.filter { $0.isVisible(to: user) }
    }
    private var offline: Bool {
        guard let section = repository.sections.values.first(where: { $0.fromOfflineCache }) else { return false }
        return section.updatedAt != nil
    }

    var body: some View {
        NavigationStack {
            List {
                hero
                if offline {
                    Section { OfflineBanner(visible: true) }
                }
                quickActions
                ForEach(groups) { group in
                    let sections = group.sections.filter { visibleSections.contains($0) }
                    if !sections.isEmpty {
                        Section {
                            ForEach(sections) { section in
                                NavigationLink(value: section) { moduleRow(section) }
                            }
                        } header: {
                            LocalizedText(group.key)
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle(L10n.string("app.name", language: language))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if visibleSections.contains(.scanner) {
                    ToolbarItem(placement: .navigationBarLeading) {
                        NavigationLink(value: .scanner) {
                            Image(systemName: ERPSection.scanner.symbol)
                        }
                        .accessibilityLabel(L10n.string(ERPSection.scanner.titleKey, language: language))
                    }
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    NavigationLink(value: .outbox) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: ERPSection.outbox.symbol)
                            if !replay.entries.isEmpty {
                                Text("\(replay.entries.count)")
                                    .font(.caption2.bold())
                                    .foregroundStyle(.white)
                                    .padding(4)
                                    .background(NativeTheme.accent, in: Capsule())
                                    .offset(x: 8, y: -8)
                            }
                        }
                    }
                    .accessibilityLabel(L10n.string(ERPSection.outbox.titleKey, language: language))
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        Task {
                            await sessions.validate()
                            await repository.refreshVisible()
                            await replay.refresh()
                            await replay.replayForeground()
                            await relay.syncNow()
                            await repository.refreshVisible()
                        }
                    } label: { Image(systemName: "arrow.clockwise") }
                }
            }
            .refreshable {
                await sessions.validate()
                await repository.refreshVisible()
                await replay.refresh()
                await replay.replayForeground()
                await relay.syncNow()
                await repository.refreshVisible()
            }
            .navigationDestination(for: ERPSection.self) { destination($0) }
        }
    }

    private var hero: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    LocalizedText("home.greeting").font(.caption).foregroundStyle(.white.opacity(0.75))
                    Text(sessions.session?.user.displayName ?? "")
                        .font(.title2.bold())
                        .foregroundStyle(.white)
                }
                Spacer()
                Image(systemName: "steeringwheel")
                    .font(.system(size: 28, weight: .semibold))
                    .foregroundStyle(NativeTheme.gold)
            }
            Divider().overlay(.white.opacity(0.2))
            HStack(spacing: 12) {
                Label(replay.entries.isEmpty ? L10n.string("common.online", language: language) : "\(replay.entries.count) \(L10n.string("home.sync", language: language))",
                      systemImage: replay.entries.isEmpty ? "checkmark.circle.fill" : "arrow.triangle.2.circlepath")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.white)
                Spacer()
                if let origin = sessions.session?.origin {
                    Text(ServerOrigin(origin)?.host ?? origin)
                        .font(.caption2)
                        .foregroundStyle(.white.opacity(0.7))
                        .lineLimit(1)
                }
            }
        }
        .padding(20)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LinearGradient(colors: [NativeTheme.navy, Color(hex: 0x233B68)], startPoint: .topLeading, endPoint: .bottomTrailing))
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
        .listRowBackground(Color.clear)
    }

    private var quickActions: some View {
        Section {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 12) {
                    if sessions.session?.user.map(ERPSection.students.canWrite(as:)) == true {
                        quickAction("students.admission", "person.crop.circle.badge.plus") {
                            AdmissionFormView(repository: repository, replay: replay)
                        }
                    }
                    if sessions.session?.user.map(ERPSection.payments.canWrite(as:)) == true {
                        quickAction("payments.new", "indianrupeisign.circle") {
                            PaymentFormView(repository: repository, replay: replay)
                        }
                    }
                    if sessions.session?.user.map(ERPSection.billing.canWrite(as:)) == true {
                        quickAction("billing.new", "doc.badge.plus") {
                            InvoiceFormView(repository: repository, replay: replay)
                        }
                    }
                    if visibleSections.contains(.scanner) {
                        quickAction("nav.scanner", "qrcode.viewfinder") {
                            ScannerView(repository: repository)
                        }
                    }
                }
                .padding(.vertical, 4)
            }
        } header: { LocalizedText("home.quick_action") }
    }

    private func quickAction<Destination: View>(_ key: String, _ symbol: String, @ViewBuilder destination: () -> Destination) -> some View {
        NavigationLink { destination() } label: {
            VStack(spacing: 9) {
                Image(systemName: symbol).font(.title3.weight(.semibold))
                LocalizedText(key).font(.caption.weight(.semibold)).lineLimit(2)
            }
            .foregroundStyle(NativeTheme.accent)
            .frame(width: 118, height: 88)
            .background(NativeTheme.accent.opacity(0.08))
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private func moduleRow(_ section: ERPSection) -> some View {
        HStack(spacing: 14) {
            Image(systemName: section.symbol)
                .font(.title3)
                .foregroundStyle(.white)
                .frame(width: 42, height: 42)
                .background(sectionColor(section), in: RoundedRectangle(cornerRadius: 13, style: .continuous))
            VStack(alignment: .leading, spacing: 3) {
                LocalizedText(section.titleKey).font(.headline)
                if section == .outbox, !replay.entries.isEmpty {
                    Text("\(replay.entries.count) \(L10n.string("common.queued", language: language))")
                        .font(.caption).foregroundStyle(NativeTheme.warning)
                }
            }
            Spacer()
            Image(systemName: "chevron.right").font(.caption.weight(.bold)).foregroundStyle(.tertiary)
        }
        .padding(.vertical, 4)
    }

    private func sectionColor(_ section: ERPSection) -> Color {
        switch section {
        case .payments, .billing: return NativeTheme.success
        case .expenses: return NativeTheme.warning
        case .users, .settings, .outbox: return NativeTheme.navy
        default: return NativeTheme.accent
        }
    }

    @ViewBuilder private func destination(_ section: ERPSection) -> some View {
        switch section {
        case .dashboard:
            DashboardView(repository: repository, privacyEnabled: sessions.session?.user.blurDashboard ?? false)
        case .statement, .revenue, .profit, .reports, .debtors:
            NativeSummaryView(section: section, repository: repository, replay: replay,
                              canEditPayments: sessions.session?.user.permits("payments") == true)
        case .search:
            GlobalSearchView(repository: repository, replay: replay)
        case .students:
            StudentListView(repository: repository, replay: replay,
                            canEdit: sessions.session?.user.map(ERPSection.students.canWrite(as:)) == true)
        case .courses:
            CourseListView(repository: repository, replay: replay,
                           canEdit: sessions.session?.user.map(ERPSection.courses.canWrite(as:)) == true)
        case .payments:
            PaymentListView(repository: repository, replay: replay, canEdit: sessions.session?.user.permits("payments") == true)
        case .billing:
            InvoiceListView(repository: repository, replay: replay, canEdit: sessions.session?.user.permits("billing") == true)
        case .scanner:
            ScannerView(repository: repository)
        case .outbox:
            OutboxView(replay: replay)
        case .settings:
            SettingsView(sessions: sessions, replay: replay, relay: relay)
        default:
            if let metadata = BuiltInMetadata.forSection(section) {
                RecordListView(section: section, metadata: metadata, repository: repository, replay: replay,
                               canEdit: sessions.session?.user.map(section.canWrite(as:)) == true)
            }
        }
    }
}
