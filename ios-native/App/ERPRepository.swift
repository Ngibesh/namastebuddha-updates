import Foundation
import SwiftUI

public struct CachedSection: Sendable {
    public var rows: [JSONValue]
    public var object: JSONValue?
    public var updatedAt: Date?
    public var fromOfflineCache: Bool = false

    public init(rows: [JSONValue] = [], object: JSONValue? = nil, updatedAt: Date? = nil,
                fromOfflineCache: Bool = false) {
        self.rows = rows
        self.object = object
        self.updatedAt = updatedAt
        self.fromOfflineCache = fromOfflineCache
    }
}

public struct ERPSearchResult: Identifiable, Sendable {
    public let id: String
    public let section: ERPSection
    public let kind: String
    public let record: JSONValue
    public let title: String
    public let subtitle: String

    public init(section: ERPSection, kind: String, record: JSONValue, title: String, subtitle: String) {
        self.section = section
        self.kind = kind
        self.record = record
        self.title = title
        self.subtitle = subtitle
        let recordID = record["id"]?.intValue.map(String.init) ?? title
        self.id = "\(section.rawValue):\(kind):\(recordID)"
    }
}

public struct ERPSearchResponse: Sendable {
    public let results: [ERPSearchResult]
    public let fromOfflineCache: Bool
    public init(results: [ERPSearchResult], fromOfflineCache: Bool) {
        self.results = results
        self.fromOfflineCache = fromOfflineCache
    }
}

@MainActor
public final class ERPRepository: ObservableObject {
    @Published public private(set) var sections: [String: CachedSection] = [:]
    @Published public private(set) var instructorReferences: [JSONValue] = []
    @Published public private(set) var loading: Set<String> = []
    @Published public var message = ""
    @Published public private(set) var openAPIData: Data?
    @Published public private(set) var lastSearchQuery = ""
    private var analyticsTask: Task<Void, Never>?
    private var analyticsTaskID: UUID?
    private var instructorReferencesLoaded = false
    private var loadingInstructorReferenceFence: IdentityFence?

    private let database: ERPDatabase
    private let sessionManager: SessionManager
    private let client = SecureAPIClient.shared

    public init(database: ERPDatabase, sessionManager: SessionManager) {
        self.database = database
        self.sessionManager = sessionManager
    }

    public func load(_ section: ERPSection, force: Bool = false) async {
        guard let session = sessionManager.session, section.isVisible(to: session.user) else { return }
        await loadSection(section, force: force)
    }

    /// Loads reference data for a form without making its section navigable.
    /// Each dependency still requires the same read grant as the server endpoint.
    public func loadDependencies(_ requiredSections: [ERPSection], force: Bool = false) async {
        guard let user = sessionManager.session?.user else { return }
        var loaded: Set<ERPSection> = []
        for section in requiredSections where loaded.insert(section).inserted && section.canRead(as: user) {
            await loadSection(section, force: force)
        }
    }

    /// Loads the active id/name picker references without requiring the full instructors section grant.
    public func loadInstructorReferences(force: Bool = false) async {
        guard let session = sessionManager.session,
              session.user.permits(any: ["students", "admissions", "enrollments", "schedule", "attendance", "instructors"]) else { return }
        let fence = session.fence
        guard loadingInstructorReferenceFence != fence, force || !instructorReferencesLoaded else { return }
        loadingInstructorReferenceFence = fence
        defer {
            if loadingInstructorReferenceFence == fence { loadingInstructorReferenceFence = nil }
        }
        do {
            let references = try await client.instructorReferences(origin: session.origin, token: session.token)
            guard sessionManager.session?.fence == fence else { return }
            instructorReferences = references.map(\.jsonValue)
            instructorReferencesLoaded = true
            message = ""
        } catch {
            guard sessionManager.session?.fence == fence else { return }
            if !instructorReferencesLoaded { message = error.localizedDescription }
        }
    }

    private func loadSection(_ section: ERPSection, force: Bool = false) async {
        guard let session = sessionManager.session, section != .settings, section != .search else { return }
        let fence = session.fence
        if loading.contains(section.rawValue) { return }
        loading.insert(section.rawValue)
        defer { loading.remove(section.rawValue) }
        if let cached = try? await database.snapshot(scope: section.rawValue, fence: fence) {
            guard sessionManager.session?.fence == fence else { return }
            applyCached(section, cached.data, cached.updatedAt)
        }
        guard sessionManager.session?.fence == fence else { return }
        if section == .revenue || section == .profit {
            await loadAnalytics(section, session: session, force: force)
            return
        }
        guard force || sections[section.rawValue] == nil, let endpoint = section.endpoint else { return }
        do {
            let value: JSONValue = try await client.json(origin: session.origin, path: endpoint.path,
                                                         token: session.token)
            guard sessionManager.session?.fence == fence else { return }
            let data = try value.jsonData()
            try await database.putSnapshot(scope: section.rawValue, fence: fence, data: data)
            guard sessionManager.session?.fence == fence else { return }
            apply(section, value)
            message = ""
        } catch {
            if sections[section.rawValue] == nil {
                message = error.localizedDescription
            }
        }
    }

    /// Re-reads relay-built section snapshots without replacing them with direct HTTP data.
    public func reloadRelaySnapshots() async {
        guard let session = sessionManager.session else { return }
        for section in [ERPSection.students, .enrollments, .payments, .billing]
            where section.isVisible(to: session.user) {
            guard let cached = try? await database.snapshot(scope: section.rawValue, fence: session.fence),
                  sessionManager.session?.fence == session.fence else { continue }
            applyCached(section, cached.data, cached.updatedAt)
        }
    }

    public func refreshVisible() async {
        guard let user = sessionManager.session?.user else { return }
        await withTaskGroup(of: Void.self) { group in
            for section in ERPSection.allCases where section.isVisible(to: user) && ![.settings, .scanner, .outbox, .search].contains(section) {
                group.addTask { await self.load(section, force: true) }
            }
        }
    }

    public func loadOpenAPI() async {
        guard let session = sessionManager.session, openAPIData == nil else { return }
        let fence = session.fence
        if let cached = try? await database.metadata(key: "openapi", fence: fence) {
            guard sessionManager.session?.fence == fence else { return }
            openAPIData = cached
        }
        do {
            let value: JSONValue = try await client.json(origin: session.origin, path: "/openapi.json", token: session.token)
            guard sessionManager.session?.fence == fence else { return }
            let data = try value.jsonData()
            try await database.putMetadata(key: "openapi", fence: fence, data: data)
            guard sessionManager.session?.fence == fence else { return }
            openAPIData = data
        } catch {
            // Built-in field metadata mirrors the current server contract and remains available offline.
        }
    }

    public func metadata(_ base: EntityMetadata) -> EntityMetadata {
        guard let data = openAPIData else { return base }
        return OpenAPIMetadataParser.merge(data, metadata: base)
    }

    public var currentUser: ERPUser? { sessionManager.session?.user }
    public func rows(_ section: ERPSection) -> [JSONValue] { sections[section.rawValue]?.rows ?? [] }
    public func object(_ section: ERPSection) -> JSONValue? { sections[section.rawValue]?.object }

    /// Drops every in-memory record before a different origin/account can reuse this repository.
    public func resetForIdentityChange() {
        analyticsTask?.cancel()
        analyticsTask = nil
        analyticsTaskID = nil
        instructorReferences = []
        instructorReferencesLoaded = false
        loadingInstructorReferenceFence = nil
        sections = [:]
        loading = []
        openAPIData = nil
        lastSearchQuery = ""
        message = ""
    }

    public func loadStudentFinancials(id: Int) async -> JSONValue? {
        let key = "student.financials.\(id)"
        let cachedSnapshot = try? await database.snapshot(scope: key, fence: userFence())
        let cached = cachedSnapshot.flatMap { try? JSONValue.decodeData($0.data) }
        guard let session = sessionManager.session else { return cached }
        do {
            let value: JSONValue = try await client.json(origin: session.origin,
                                                         path: "/api/students/\(id)/financials", token: session.token)
            let data = try value.jsonData()
            try await database.putSnapshot(scope: key, fence: session.fence, data: data)
            return value
        } catch { return cached }
    }

    public func loadReceiptLink(paymentID: Int) async -> URL? {
        guard let session = sessionManager.session else { return nil }
        do {
            let value: JSONValue = try await client.json(origin: session.origin,
                                                         path: "/api/receipts/by-payment/\(paymentID)", token: session.token)
            let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
            guard let link = value["page_url"]?.stringValue else { return nil }
            let absolute = link.hasPrefix("/") ? session.origin + link : link
            return ReceiptLinkValidator(allowedERPOrigin: session.origin,
                                        confirmedLANOrigins: confirmed).validate(absolute)
        } catch { return nil }
    }

    public func loadStudent(id: Int) async -> [String: JSONValue]? {
        let key = "student.detail.\(id)"
        let cachedSnapshot = try? await database.snapshot(scope: key, fence: userFence())
        let cached = cachedSnapshot.flatMap { try? JSONValue.decodeData($0.data).objectValue }
        guard let session = sessionManager.session else { return cached }
        do {
            let value: JSONValue = try await client.json(origin: session.origin,
                                                         path: "/api/students/\(id)", token: session.token)
            guard let object = value.objectValue else { return cached }
            let data = try value.jsonData()
            try await database.putSnapshot(scope: key, fence: session.fence, data: data)
            return object
        } catch { return cached }
    }

    public func loadInvoiceLink(billingID: Int) async -> URL? {
        guard let session = sessionManager.session else { return nil }
        do {
            let value: JSONValue = try await client.json(origin: session.origin,
                                                         path: "/api/billing/\(billingID)/invoice-link?kind=pdf", token: session.token)
            guard let link = value["url"]?.stringValue else { return nil }
            let absolute = link.hasPrefix("/") ? session.origin + link : link
            let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
            return InvoiceLinkValidator(allowedERPOrigin: session.origin,
                                        confirmedLANOrigins: confirmed).validate(absolute)
        } catch { return nil }
    }

    public func receiptPDF(url: URL) async -> Data? {
        guard let session = sessionManager.session else { return nil }
        let confirmed = Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? [])
        let validator = ReceiptLinkValidator(allowedERPOrigin: session.origin, confirmedLANOrigins: confirmed)
        guard validator.validate(url.absoluteString) != nil,
              var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        let parts = components.path.split(separator: "/")
        guard parts.count >= 2, parts.first == "receipts" else { return nil }
        components.path = "/receipts/\(parts[1])/view.pdf"
        components.query = nil
        components.fragment = nil
        guard let pdfURL = components.url,
              ReceiptLinkValidator(allowedERPOrigin: session.origin, confirmedLANOrigins: confirmed).validate(pdfURL.absoluteString) != nil else { return nil }
        return try? await client.publicDocument(url: pdfURL, allowedERPOrigin: session.origin)
    }

    public func invoicePDF(url: URL) async -> Data? {
        guard let session = sessionManager.session,
              InvoiceLinkValidator(allowedERPOrigin: session.origin,
                                   confirmedLANOrigins: Set(UserDefaults.standard.stringArray(forKey: "nb.confirmed-lan-origins") ?? []))
                .validate(url.absoluteString) != nil else { return nil }
        return try? await client.publicDocument(url: url, allowedERPOrigin: session.origin)
    }

    private func loadAnalytics(_ section: ERPSection, session: SessionSnapshot, force: Bool) async {
        if !force, let sibling = analyticsSibling(section), let object = sections[sibling.rawValue]?.object {
            sections[section.rawValue] = CachedSection(object: object, updatedAt: Date(),
                                                       fromOfflineCache: sections[sibling.rawValue]?.fromOfflineCache ?? false)
        }
        guard force || sections[section.rawValue] == nil else { return }
        if let task = analyticsTask {
            await task.value
            return
        }
        let task = Task { [weak self] in
            guard let self else { return }
            await self.fetchAnalytics(session: session)
        }
        let taskID = UUID()
        analyticsTaskID = taskID
        analyticsTask = task
        await task.value
        if analyticsTaskID == taskID { analyticsTask = nil; analyticsTaskID = nil }
    }

    private func fetchAnalytics(session: SessionSnapshot) async {
        let calendar = Calendar(identifier: .gregorian)
        let today = Date()
        let year = calendar.component(.year, from: today)
        let month = calendar.component(.month, from: today)
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        func date(_ y: Int, _ m: Int, _ d: Int) -> String {
            var components = DateComponents()
            components.calendar = calendar
            components.year = y
            components.month = m
            components.day = d
            return formatter.string(from: calendar.date(from: components) ?? today)
        }
        let monthDays = calendar.range(of: .day, in: .month, for: today)?.count ?? 31
        let day = calendar.component(.day, from: today)
        let periods: [(key: String, path: String)] = [
            ("today", "/api/statement?from=\(date(year, month, day))&to=\(date(year, month, day))"),
            ("month", "/api/statement?from=\(date(year, month, 1))&to=\(date(year, month, monthDays))"),
            ("year", "/api/statement?from=\(date(year, 1, 1))&to=\(date(year, 12, 31))"),
            ("previous_year", "/api/statement?from=\(date(year - 1, 1, 1))&to=\(date(year - 1, 12, 31))"),
            ("lifetime", "/api/statement?from=0001-01-01&to=9999-12-31")
        ]
        do {
            let values = try await withThrowingTaskGroup(of: (String, JSONValue).self) { group in
                for period in periods {
                    group.addTask {
                        (period.key, try await self.client.json(origin: session.origin, path: period.path,
                                                                token: session.token))
                    }
                }
                var result: [String: JSONValue] = [:]
                for try await (key, value) in group { result[key] = value }
                return result
            }
            guard sessionManager.session?.fence == session.fence, !Task.isCancelled else { return }
            var aggregate: [String: JSONValue] = [:]
            for key in ["today", "month", "year", "previous_year", "lifetime"] {
                aggregate[key] = analyticsPeriod(values[key] ?? .object([:]))
            }
            aggregate["monthly"] = monthlyPoints(values["year"] ?? .object([:]))
            if ERPSection.payments.isVisible(to: session.user) {
                await load(.payments)
                aggregate["recent_payments"] = .array(rows(.payments).prefix(5).map { $0 })
            }
            guard sessionManager.session?.fence == session.fence, !Task.isCancelled else { return }
            let object = JSONValue.object(aggregate)
            let data = try object.jsonData()
            for section in [ERPSection.revenue, .profit] {
                try await database.putSnapshot(scope: section.rawValue, fence: session.fence, data: data)
                guard sessionManager.session?.fence == session.fence, !Task.isCancelled else { return }
                sections[section.rawValue] = CachedSection(object: object, updatedAt: Date())
            }
            message = ""
        } catch {
            if sections[.revenue]?.object == nil && sections[.profit]?.object == nil {
                message = error.localizedDescription
            }
        }
    }

    private func analyticsSibling(_ section: ERPSection) -> ERPSection? {
        section == .revenue ? .profit : section == .profit ? .revenue : nil
    }

    private func analyticsPeriod(_ value: JSONValue) -> JSONValue {
        let income = value["income"]?.objectValue ?? [:]
        let fees = NBFinancials.decimal(income["fees"])
        let expenses = NBFinancials.decimal(value["expenses"])
        return .object([
            "revenue": NBFinancials.jsonNumber(fees),
            "income": NBFinancials.jsonNumber(NBFinancials.decimal(income["total"])),
            "other": NBFinancials.jsonNumber(NBFinancials.decimal(income["other"])),
            "expense": NBFinancials.jsonNumber(expenses),
            "profit": NBFinancials.jsonNumber(fees - expenses),
            "net": NBFinancials.jsonNumber(NBFinancials.decimal(value["net"]))
        ])
    }

    private func monthlyPoints(_ value: JSONValue) -> JSONValue {
        var totals: [String: (income: Double, expense: Double, net: Double)] = [:]
        for row in value["daily"]?.arrayValue ?? [] {
            let date = row["date"]?.stringValue ?? ""
            guard date.count >= 7 else { continue }
            let key = String(date.prefix(7))
            var total = totals[key] ?? (0, 0, 0)
            total.income += row["income"]?.doubleValue ?? 0
            total.expense += row["expense"]?.doubleValue ?? 0
            total.net += row["net"]?.doubleValue ?? 0
            totals[key] = total
        }
        return .array(totals.keys.sorted().map { key in
            let total = totals[key] ?? (0, 0, 0)
            return .object(["label": .string(key), "income": .number(total.income),
                            "expense": .number(total.expense), "net": .number(total.net)])
        })
    }

    public func search(_ query: String, force: Bool = false) async -> ERPSearchResponse {
        let normalized = normalizedQuery(query)
        guard !normalized.isEmpty, let session = sessionManager.session,
              ERPSection.search.isVisible(to: session.user) else { return ERPSearchResponse(results: [], fromOfflineCache: false) }
        lastSearchQuery = normalized
        let local = localSearch(normalized, user: session.user)
        let scope = searchScope(normalized)
        let cached = try? await database.snapshot(scope: scope, fence: session.fence)
        let cachedResults = cached.flatMap { try? decodeSearchResults($0.data, user: session.user) } ?? []
        if !force, !cachedResults.isEmpty {
            return ERPSearchResponse(results: mergeResults(cachedResults + local), fromOfflineCache: true)
        }
        var components = URLComponents()
        components.queryItems = [URLQueryItem(name: "kind", value: "all"),
                                 URLQueryItem(name: "q", value: query.trimmingCharacters(in: .whitespacesAndNewlines)),
                                 URLQueryItem(name: "limit", value: "20")]
        let path = "/api/suggest?\(components.query ?? "")"
        do {
            let value: JSONValue = try await client.json(origin: session.origin, path: path, token: session.token)
            guard sessionManager.session?.fence == session.fence else { return ERPSearchResponse(results: [], fromOfflineCache: false) }
            let server = decodeSearchResults(value, user: session.user)
            let results = mergeResults(server + local)
            let data = try encodeSearchResults(results).jsonData()
            try await database.putSnapshot(scope: scope, fence: session.fence, data: data)
            try? await database.putMetadata(key: "search.last_query", fence: session.fence,
                                            data: Data(normalized.utf8))
            guard sessionManager.session?.fence == session.fence else { return ERPSearchResponse(results: [], fromOfflineCache: false) }
            return ERPSearchResponse(results: results, fromOfflineCache: false)
        } catch {
            let results = mergeResults(cachedResults + local)
            if !results.isEmpty {
                try? await database.putMetadata(key: "search.last_query", fence: session.fence,
                                                data: Data(normalized.utf8))
            }
            return ERPSearchResponse(results: results, fromOfflineCache: true)
        }
    }

    public func restoreSearch() async -> ERPSearchResponse {
        guard lastSearchQuery.isEmpty, let session = sessionManager.session,
              let data = try? await database.metadata(key: "search.last_query", fence: session.fence),
              let query = String(data: data, encoding: .utf8), !query.isEmpty else {
            return ERPSearchResponse(results: [], fromOfflineCache: false)
        }
        return await search(query)
    }

    public func studentSuggestions(_ query: String) async -> [[String: JSONValue]] {
        let normalized = normalizedQuery(query)
        guard let session = sessionManager.session,
              session.user.permits(any: ["students", "admissions", "attendance"]) else { return [] }
        let local = rows(.students).compactMap(\.objectValue).filter {
            normalized.isEmpty || [$0.string("name"), $0.string("admission_no"), $0.string("phone")]
                .contains { $0.localizedCaseInsensitiveContains(normalized) }
        }.prefix(20).map { row in
            var suggestion = row
            suggestion["label"] = .string(row.string("name"))
            suggestion["meta"] = .string([row.string("admission_no"), row.string("phone")]
                .filter { !$0.isEmpty }.joined(separator: " · "))
            return suggestion
        }
        guard !normalized.isEmpty else { return local }
        let scope = "student.suggest.\(normalized.prefix(160))"
        let cachedSnapshot = try? await database.snapshot(scope: scope, fence: session.fence)
        let cachedValue = cachedSnapshot.flatMap { try? JSONValue.decodeData($0.data) }
        let cached = cachedValue?["suggestions"]?.arrayValue?.compactMap(\.objectValue) ?? []
        var components = URLComponents()
        components.queryItems = [URLQueryItem(name: "kind", value: "student"),
                                 URLQueryItem(name: "q", value: query.trimmingCharacters(in: .whitespacesAndNewlines)),
                                 URLQueryItem(name: "limit", value: "20")]
        do {
            let value: JSONValue = try await client.json(origin: session.origin,
                                                         path: "/api/suggest?\(components.query ?? "")",
                                                         token: session.token)
            guard sessionManager.session?.fence == session.fence else { return cached }
            let suggestions = value["suggestions"]?.arrayValue?.compactMap(\.objectValue) ?? []
            try? await database.putSnapshot(scope: scope, fence: session.fence,
                                            data: try JSONValue.object(["suggestions": .array(suggestions.map { .object($0) })]).jsonData())
            return suggestions
        } catch { return cached.isEmpty ? local : cached }
    }

    private func localSearch(_ query: String, user: ERPUser) -> [ERPSearchResult] {
        let keys = ["name", "full_name", "student_name", "admission_no", "phone", "email", "reg_no",
                    "model", "license_no", "cert_no", "invoice_no", "receipt_no", "item", "message",
                    "action", "course_name", "package_name", "type", "asset_no", "check_in", "check_out", "admission_date"]
        var results: [ERPSearchResult] = []
        for section in ERPSection.businessSections where section.isVisible(to: user) {
            for row in rows(section).compactMap(\.objectValue) {
                guard keys.contains(where: { row[$0]?.stringValue?.localizedCaseInsensitiveContains(query) == true }) else { continue }
                let metadata = BuiltInMetadata.forSection(section)
                let titleKey = metadata?.titleKeyPath ?? searchTitleKey(section)
                let title = row[titleKey]?.stringValue ?? row.string("label")
                guard !title.isEmpty else { continue }
                let subtitleKeys = metadata?.subtitleKeyPaths ?? searchSubtitleKeys(section)
                let subtitle = subtitleKeys.map { row[$0]?.stringValue ?? "" }.filter { !$0.isEmpty }.joined(separator: " · ")
                results.append(ERPSearchResult(section: section, kind: section.mobileModuleID ?? section.rawValue,
                                               record: .object(row), title: title, subtitle: subtitle))
            }
        }
        return Array(results.prefix(100))
    }

    private func searchTitleKey(_ section: ERPSection) -> String {
        switch section {
        case .payments: return "receipt_no"
        case .billing: return "invoice_no"
        case .students, .debtors: return "name"
        case .enrollments: return "student_name"
        default: return "name"
        }
    }

    private func searchSubtitleKeys(_ section: ERPSection) -> [String] {
        switch section {
        case .payments: return ["student_name", "date", "amount"]
        case .billing: return ["student_name", "date", "due"]
        case .students, .debtors: return ["admission_no", "phone", "course_name"]
        case .enrollments: return ["course_name", "status"]
        default: return ["date", "status", "phone"]
        }
    }

    private func decodeSearchResults(_ value: JSONValue, user: ERPUser) -> [ERPSearchResult] {
        (value["results"]?.arrayValue ?? []).compactMap { item in
            guard let record = item.objectValue else { return nil }
            let cachedSection = item.string("section")
            let section = ERPSection.allCases.first { $0.rawValue == cachedSection } ?? searchSection(record: record)
            guard let section, section.isVisible(to: user) else { return nil }
            let recordKind = record.string("kind")
            let kind = item.string("kind").isEmpty ? recordKind : item.string("kind")
            let recordTitle = record.string("label").isEmpty ? record.string("name") : record.string("label")
            let title = item.string("title").isEmpty ? recordTitle : item.string("title")
            guard !title.isEmpty else { return nil }
            let subtitle = item["subtitle"]?.stringValue ?? record.string("meta")
            return ERPSearchResult(section: section, kind: kind.isEmpty ? section.rawValue : kind,
                                   record: .object(record), title: title, subtitle: subtitle)
        }
    }

    private func searchSection(record: [String: JSONValue]) -> ERPSection? {
        let route = record.string("route")
        switch record.string("kind") {
        case "student": return .students
        case "course", "package": return .courses
        case "receipt": return .payments
        case "invoice": return .billing
        default:
            switch route {
            case "students": return .students
            case "courses": return .courses
            case "payments": return .payments
            case "billing": return .billing
            default:
                let kind = record.string("kind")
                let id = kind.isEmpty ? route : kind
                guard !id.isEmpty else { return nil }
                return ERPSection.allCases.first { $0.mobileModuleID == id || $0.rawValue == id }
            }
        }
    }

    private func encodeSearchResults(_ results: [ERPSearchResult]) -> JSONValue {
        .object(["results": .array(results.map { result in
            .object(["section": .string(result.section.rawValue), "kind": .string(result.kind),
                     "record": result.record, "title": .string(result.title), "subtitle": .string(result.subtitle)])
        })])
    }

    private func mergeResults(_ results: [ERPSearchResult]) -> [ERPSearchResult] {
        var seen: Set<String> = []
        return results.filter { seen.insert($0.id).inserted }
    }

    private func normalizedQuery(_ query: String) -> String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: { $0.isWhitespace }).joined(separator: " ").lowercased()
    }

    private func searchScope(_ query: String) -> String { "search.\(query.prefix(160))" }

    private func apply(_ section: ERPSection, _ value: JSONValue) {
        let rows = section.endpoint?.responseKey.flatMap { value[$0]?.arrayValue } ?? []
        sections[section.rawValue] = CachedSection(rows: rows, object: value, updatedAt: Date())
    }

    private func applyCached(_ section: ERPSection, _ data: Data, _ date: Date) {
        guard let value = try? JSONValue.decodeData(data) else { return }
        let rows = section.endpoint?.responseKey.flatMap { value[$0]?.arrayValue } ?? []
        sections[section.rawValue] = CachedSection(rows: rows, object: value, updatedAt: date, fromOfflineCache: true)
    }

    private func userFence() -> IdentityFence {
        sessionManager.session?.fence ?? IdentityFence(origin: "", userID: 0, username: "")
    }
}
