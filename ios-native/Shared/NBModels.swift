import Foundation

public struct ERPUser: Codable, Equatable, Identifiable, Sendable {
    public let id: Int
    public let username: String
    public let fullName: String
    public let role: String
    public let permissions: [String: Bool]
    public var mustChangePassword: Bool
    public let blurDashboard: Bool

    enum CodingKeys: String, CodingKey {
        case id, username, role, permissions
        case fullName = "full_name"
        case mustChangePassword = "must_change_password"
        case blurDashboard = "blur_dashboard"
    }

    public var isAdmin: Bool {
        ["admin", "administrator", "super administrator"].contains(role.lowercased())
    }

    public func permits(_ key: String) -> Bool {
        isAdmin || (permissions[key] ?? false)
    }

    public func permits(any keys: [String]) -> Bool {
        isAdmin || keys.contains(where: permits)
    }

    public var displayName: String { fullName.isEmpty ? username : fullName }
}

public struct SessionSnapshot: Codable, Equatable, Sendable {
    public let token: String
    public let origin: String
    public let user: ERPUser
    public let savedAt: Date
    public let passwordVerifier: String?

    public var fence: IdentityFence {
        IdentityFence(origin: origin, userID: user.id, username: user.username)
    }
}

public struct IdentityFence: Codable, Equatable, Hashable, Sendable {
    public let origin: String
    public let userID: Int
    public let username: String

    public var encoded: String {
        "\(origin)|\(userID)|\(username)"
    }

    public init(origin: String, userID: Int, username: String) {
        self.origin = origin
        self.userID = userID
        self.username = username
    }
}

public struct ERPEndpoint: Sendable, Equatable {
    public let path: String
    public let responseKey: String?

    public init(path: String, responseKey: String? = nil) {
        self.path = path
        self.responseKey = responseKey
    }
}

public enum ERPSection: String, CaseIterable, Identifiable, Hashable, Sendable {
    case dashboard
    case statement
    case revenue
    case profit
    case search
    case students
    case courses
    case services
    case inquiries
    case debtors
    case enrollments
    case payments
    case billing
    case expenses
    case incomes
    case attendance
    case staffAttendance
    case schedules
    case licenseTests
    case certificates
    case instructors
    case vehicles
    case employees
    case inventory
    case assets
    case reports
    case notifications
    case users
    case auditLog
    case scanner
    case outbox
    case settings

    public var id: String { rawValue }
    public var symbol: String {
        switch self {
        case .dashboard: return "square.grid.2x2.fill"
        case .statement: return "book.closed"
        case .revenue: return "chart.line.uptrend.xyaxis"
        case .profit: return "chart.bar.xaxis"
        case .search: return "magnifyingglass"
        case .students: return "person.3.fill"
        case .courses: return "book.closed.fill"
        case .services: return "wrench.and.screwdriver.fill"
        case .inquiries: return "phone.bubble.fill"
        case .debtors: return "list.bullet.rectangle"
        case .enrollments: return "person.text.rectangle.fill"
        case .payments: return "indianrupeisign.circle.fill"
        case .billing: return "doc.text.fill"
        case .expenses: return "wallet.pass.fill"
        case .incomes: return "arrow.down.left.circle.fill"
        case .attendance: return "checkmark.circle.fill"
        case .staffAttendance: return "person.2.fill"
        case .schedules: return "calendar.badge.clock"
        case .licenseTests: return "doc.badge.gearshape"
        case .certificates: return "rosette"
        case .instructors: return "person.badge.plus.fill"
        case .vehicles: return "car.fill"
        case .employees: return "person.crop.rectangle.badge.plus"
        case .inventory: return "shippingbox.fill"
        case .assets: return "building.2.fill"
        case .reports: return "chart.xyaxis.line"
        case .notifications: return "bell.badge.fill"
        case .users: return "person.badge.key.fill"
        case .auditLog: return "list.bullet.clipboard.fill"
        case .scanner: return "qrcode.viewfinder"
        case .outbox: return "arrow.triangle.2.circlepath"
        case .settings: return "gearshape.fill"
        }
    }

    public var titleKey: String {
        switch self {
        case .dashboard: return "nav.dashboard"
        case .statement: return "nav.statement"
        case .revenue: return "nav.revenue"
        case .profit: return "nav.profit"
        case .search: return "nav.search"
        case .students: return "nav.students"
        case .courses: return "nav.courses"
        case .services: return "nav.services"
        case .inquiries: return "nav.inquiries"
        case .debtors: return "nav.debtors"
        case .enrollments: return "nav.enrollments"
        case .payments: return "nav.payments"
        case .billing: return "nav.billing"
        case .expenses: return "nav.expenses"
        case .incomes: return "nav.incomes"
        case .attendance: return "nav.attendance"
        case .staffAttendance: return "nav.staff_attendance"
        case .schedules: return "nav.schedules"
        case .licenseTests: return "nav.license_tests"
        case .certificates: return "nav.certificates"
        case .instructors: return "nav.instructors"
        case .vehicles: return "nav.vehicles"
        case .employees: return "nav.employees"
        case .inventory: return "nav.inventory"
        case .assets: return "nav.assets"
        case .reports: return "nav.reports"
        case .notifications: return "nav.notifications"
        case .users: return "nav.users"
        case .auditLog: return "nav.audit_log"
        case .scanner: return "nav.scanner"
        case .outbox: return "nav.outbox"
        case .settings: return "nav.settings"
        }
    }

    /// The exact mobile catalog key. The billing section corresponds to mobile's `invoices` module.
    public var mobileModuleID: String? {
        switch self {
        case .statement: return "statement"
        case .revenue: return "revenue"
        case .profit: return "profit"
        case .search: return "search"
        case .courses: return "courses"
        case .services: return "services"
        case .students: return "students"
        case .inquiries: return "inquiries"
        case .debtors: return "debtors"
        case .enrollments: return "enrollments"
        case .payments: return "payments"
        case .billing: return "invoices"
        case .expenses: return "expenses"
        case .incomes: return "incomes"
        case .attendance: return "attendance"
        case .staffAttendance: return "staff_attendance"
        case .schedules: return "scheduling"
        case .licenseTests: return "license_tests"
        case .certificates: return "certificates"
        case .instructors: return "instructors"
        case .vehicles: return "vehicles"
        case .employees: return "employees"
        case .inventory: return "inventory"
        case .assets: return "assets"
        case .reports: return "reports"
        case .notifications: return "notifications"
        case .users: return "users"
        case .auditLog: return "audit_log"
        default: return nil
        }
    }

    public static let businessSections: [ERPSection] = [
        .statement, .revenue, .profit, .search, .courses, .services, .students, .inquiries,
        .debtors, .enrollments, .payments, .billing, .expenses, .incomes, .attendance,
        .staffAttendance, .schedules, .licenseTests, .certificates, .instructors, .vehicles,
        .employees, .inventory, .assets, .reports, .notifications, .users, .auditLog
    ]

    public var navigationGroupKey: String {
        switch self {
        case .dashboard, .statement, .revenue, .profit, .reports: return "group.overview"
        case .students, .courses, .services, .inquiries, .enrollments, .attendance,
             .staffAttendance, .licenseTests, .certificates, .instructors, .search: return "group.people"
        case .payments, .billing, .expenses, .incomes, .debtors: return "group.finance"
        case .schedules, .vehicles, .employees, .inventory, .assets, .notifications: return "group.operations"
        case .users, .auditLog, .outbox, .scanner, .settings: return "group.administration"
        }
    }

    public static var navigationGroups: [(key: String, sections: [ERPSection])] {
        ["group.overview", "group.people", "group.finance", "group.operations", "group.administration"].map { key in
            (key: key, sections: allCases.filter { $0.navigationGroupKey == key })
        }
    }

    /// Mirrors mobile.html MODULE_PERM/NAV_ROUTE_PERM. Users and audit log are admin-only.
    public var navigationPermission: String? {
        switch self {
        case .dashboard: return "dashboard"
        case .statement, .revenue, .profit: return "statement"
        case .search, .students: return "students"
        case .courses: return "courses"
        case .services: return "services"
        case .inquiries: return "inquiries"
        case .debtors: return "debtors"
        case .enrollments: return "enrollments"
        case .payments: return "payments"
        case .billing: return "billing"
        case .expenses: return "expenses"
        case .incomes: return "incomes"
        case .attendance: return "attendance"
        case .staffAttendance: return "staff"
        case .schedules: return "schedule"
        case .licenseTests: return "tests"
        case .certificates: return "certificates"
        case .instructors: return "instructors"
        case .vehicles: return "vehicles"
        case .employees: return "employees"
        case .inventory: return "inventory"
        case .assets: return "assets"
        case .reports: return "reports"
        case .notifications: return "notifications"
        case .users, .auditLog: return "__admin__"
        case .scanner: return "payments"
        case .outbox, .settings: return nil
        }
    }

    /// Server read gates, including reference reads needed by forms and summaries.
    public var readPermissions: [String] {
        switch self {
        case .dashboard: return []
        case .statement, .revenue, .profit: return ["statement", "reports", "payments"]
        case .reports: return ["reports"]
        case .students:
            return ["students", "admissions", "payments", "billing", "debtors"]
        case .courses:
            return ["courses", "services", "students", "admissions", "payments", "billing", "enrollments"]
        case .enrollments: return []
        case .payments: return ["payments", "statement", "reports"]
        case .scanner: return ["payments"]
        case .billing: return ["billing", "statement", "reports"]
        case .debtors: return ["debtors", "payments", "students"]
        case .search:
            return ["students", "admissions", "attendance", "courses", "payments", "billing"]
        case .users, .auditLog: return ["__admin__"]
        case .outbox, .settings: return []
        default:
            guard let permission = navigationPermission else { return [] }
            return [permission]
        }
    }

    public func canRead(as user: ERPUser) -> Bool {
        guard !readPermissions.isEmpty else { return false }
        if readPermissions.contains("__admin__") { return user.isAdmin }
        return user.permits(any: readPermissions)
    }

    /// Match the server's explicit mutation grants, including delegated finance roles.
    public var writePermissions: [String] {
        switch self {
        case .students: return ["students", "admissions"]
        case .enrollments: return ["enrollments", "students"]
        case .payments: return ["payments"]
        case .billing: return ["billing"]
        case .users: return ["__admin__"]
        case .courses: return ["courses"]
        case .services: return ["services"]
        case .inquiries: return ["inquiries"]
        case .expenses: return ["expenses"]
        case .incomes: return ["incomes"]
        case .attendance: return ["attendance"]
        case .staffAttendance: return ["staff"]
        case .schedules: return ["schedule"]
        case .licenseTests: return ["tests"]
        case .certificates: return ["certificates"]
        case .instructors: return ["instructors"]
        case .vehicles: return ["vehicles"]
        case .employees: return ["employees"]
        case .inventory: return ["inventory"]
        case .assets: return ["assets"]
        case .notifications: return ["notifications"]
        default: return []
        }
    }

    public var writePermission: String? { writePermissions.first }

    public var isVisible(to user: ERPUser) -> Bool {
        guard let permission = navigationPermission else { return true }
        return permission == "__admin__" ? user.isAdmin : user.permits(permission)
    }

    public func canWrite(as user: ERPUser) -> Bool {
        guard !writePermissions.isEmpty else { return false }
        if writePermissions.contains("__admin__") { return user.isAdmin }
        return user.permits(any: writePermissions)
    }

    /// API table name used by RECORD_TABLES or the equivalent named-route resource.
    public var recordTable: String? {
        switch self {
        case .billing: return "billing"
        case .expenses: return "expenses"
        case .incomes: return "incomes"
        case .attendance: return "attendance"
        case .staffAttendance: return "staff_attendance"
        case .schedules: return "scheduling"
        case .licenseTests: return "license_tests"
        case .certificates: return "certificates"
        case .instructors: return "instructors"
        case .vehicles: return "vehicles"
        case .employees: return "employees"
        case .inventory: return "inventory"
        case .assets: return "assets"
        case .inquiries: return "inquiries"
        case .notifications: return "notifications"
        case .services: return "services"
        case .users: return "users"
        case .auditLog: return "audit_log"
        default: return nil
        }
    }

    public var endpoint: ERPEndpoint? {
        switch self {
        case .dashboard: return ERPEndpoint(path: "/api/dashboard")
        case .statement, .revenue, .profit: return ERPEndpoint(path: "/api/statement")
        case .search: return ERPEndpoint(path: "/api/suggest?kind=all&limit=20", responseKey: "results")
        case .students: return ERPEndpoint(path: "/api/students?limit=500", responseKey: "students")
        case .courses: return ERPEndpoint(path: "/api/courses?include_deleted=1", responseKey: "courses")
        case .services: return recordEndpoint("services")
        case .inquiries: return recordEndpoint("inquiries")
        case .debtors: return ERPEndpoint(path: "/api/debtors", responseKey: "debtors")
        case .enrollments: return ERPEndpoint(path: "/api/enrollments", responseKey: "enrollments")
        case .payments: return ERPEndpoint(path: "/api/payments?limit=1000", responseKey: "payments")
        case .billing: return ERPEndpoint(path: "/api/billing?limit=1000", responseKey: "billing")
        case .reports: return ERPEndpoint(path: "/api/reports/summary")
        case .users: return ERPEndpoint(path: "/api/users", responseKey: "users")
        case .auditLog: return ERPEndpoint(path: "/api/records?table=audit_log&limit=200", responseKey: "records")
        case .scanner, .outbox, .settings: return nil
        default:
            guard let table = recordTable else { return nil }
            return recordEndpoint(table)
        }
    }

    private func recordEndpoint(_ table: String) -> ERPEndpoint {
        ERPEndpoint(path: "/api/records?table=\(table)&limit=2000", responseKey: "records")
    }
}

public enum QueueState: String, Codable, Sendable {
    case pending
    case sending
    case failed
    case fenced
    case completed
}

public enum MutationKind: String, Codable, Sendable {
    case admission
    case payment
    case invoice
    case course
    case expense
    case schedule
    case user
    case generic
}

public struct MutationDescriptor: Sendable {
    public let kind: MutationKind
    public let title: String
    public let method: String
    public let path: String
    public let body: [String: JSONValue]

    public init(kind: MutationKind, title: String, method: String, path: String, body: [String: JSONValue]) throws {
        guard Self.isSafeRelativePath(path) else { throw MutationError.unsafePath }
        guard ["GET", "POST", "PATCH", "PUT", "DELETE"].contains(method.uppercased()) else {
            throw MutationError.unsafeMethod
        }
        self.kind = kind
        self.title = title
        self.method = method.uppercased()
        self.path = path
        self.body = body
    }

    public static func isSafeRelativePath(_ path: String) -> Bool {
        guard path.hasPrefix("/api/"), !path.contains("//"), !path.contains("\\"),
              let url = URLComponents(string: path), url.scheme == nil, url.host == nil,
              url.fragment == nil else { return false }
        return url.path.hasPrefix("/api/")
    }
}

public enum MutationError: Error, LocalizedError {
    case unsafePath
    case unsafeMethod
    case emptyIdentityFence
    case duplicateMutation

    public var errorDescription: String? {
        switch self {
        case .unsafePath: return "Only validated relative ERP API paths are accepted."
        case .unsafeMethod: return "Unsupported mutation method."
        case .emptyIdentityFence: return "A verified connection and signed-in identity are required."
        case .duplicateMutation: return "This change is already queued."
        }
    }
}

public struct QueuedMutation: Codable, Identifiable, Equatable, Sendable {
    public let id: UUID
    public let sequence: Int64
    public let kind: MutationKind
    public let title: String
    public let method: String
    public let path: String
    public let bodyJSON: String
    public let idempotencyKey: String
    public let fence: IdentityFence
    public let createdAt: Date
    public var attempts: Int
    public var nextAttemptAt: Date
    public var leaseUntil: Date?
    public var state: QueueState
    public var lastHTTPStatus: Int?
    public var lastError: String?
    public var acknowledgementJSON: String?
    public var completedAt: Date?

    public init(id: UUID = UUID(), kind: MutationKind, title: String, method: String, path: String,
                bodyJSON: String, idempotencyKey: String = UUID().uuidString,
                fence: IdentityFence, sequence: Int64 = 0, createdAt: Date = Date(),
                attempts: Int = 0, nextAttemptAt: Date = Date(), leaseUntil: Date? = nil,
                state: QueueState = .pending, lastHTTPStatus: Int? = nil,
                lastError: String? = nil, acknowledgementJSON: String? = nil,
                completedAt: Date? = nil) {
        self.id = id
        self.sequence = sequence
        self.kind = kind
        self.title = title
        self.method = method
        self.path = path
        self.bodyJSON = bodyJSON
        self.idempotencyKey = idempotencyKey
        self.fence = fence
        self.createdAt = createdAt
        self.attempts = attempts
        self.nextAttemptAt = nextAttemptAt
        self.leaseUntil = leaseUntil
        self.state = state
        self.lastHTTPStatus = lastHTTPStatus
        self.lastError = lastError
        self.acknowledgementJSON = acknowledgementJSON
        self.completedAt = completedAt
    }

    public var bodyData: Data? { Data(bodyJSON.utf8) }
}

public struct APIHTTPResult: Sendable {
    public let status: Int
    public let data: Data
    public let headers: [String: String]

    public init(status: Int, data: Data = Data(), headers: [String: String] = [:]) {
        self.status = status
        self.data = data
        self.headers = headers
    }

    public var replayAcknowledgement: Bool {
        guard !data.isEmpty, let object = try? JSONValue.decodeData(data),
              object["idempotent_replay"]?.boolValue == true else { return false }
        return true
    }

    public var detail: String {
        guard !data.isEmpty, let object = try? JSONValue.decodeData(data) else { return "" }
        if let detail = object["detail"]?.stringValue { return detail }
        if let message = object["message"]?.stringValue { return message }
        return ""
    }
}

public enum ReplayDecision: Sendable {
    case acknowledged
    case retry
    case failed
    case authenticationExpired
}

public enum ReplayClassifier {
    public static func classify(_ response: APIHTTPResult, method: String) -> ReplayDecision {
        if (200..<300).contains(response.status) { return .acknowledged }
        if response.status == 409 && response.replayAcknowledgement { return .acknowledged }
        let detail = response.detail.lowercased()
        if response.status == 409 && (detail.contains("duplicate acknowledgement") || detail.contains("idempotency replay")) {
            return .acknowledged
        }
        // A repeated DELETE of an already-absent resource has reached its intended state.
        if response.status == 404 && method.uppercased() == "DELETE" && detail.contains("not found") {
            return .acknowledged
        }
        if response.status == 401 { return .authenticationExpired }
        if response.status == 408 || response.status == 425 || response.status == 429 || response.status >= 500 {
            return .retry
        }
        return .failed
    }
}

public struct RetryPolicy: Sendable {
    public let baseSeconds: Double
    public let maximumSeconds: Double
    public let now: () -> Date

    public init(baseSeconds: Double = 1, maximumSeconds: Double = 300, now: @escaping () -> Date = Date.init) {
        self.baseSeconds = baseSeconds
        self.maximumSeconds = maximumSeconds
        self.now = now
    }

    public func delay(attempts: Int) -> TimeInterval {
        guard attempts > 0 else { return 0 }
        let exponential = min(maximumSeconds, baseSeconds * pow(2, Double(min(attempts - 1, 16))))
        return max(0, min(maximumSeconds, exponential))
    }

    public func nextAttempt(attempts: Int) -> Date {
        now().addingTimeInterval(delay(attempts: attempts))
    }
}

public protocol MutationTransport: Sendable {
    func send(_ mutation: QueuedMutation, token: String) async throws -> APIHTTPResult
}

public enum MutationTransportError: Error, LocalizedError {
    case unauthorized
    case offline
    case invalidResponse

    public var errorDescription: String? {
        switch self {
        case .unauthorized: return "Session expired. Sign in again to resume replay."
        case .offline: return "No verified connection is available."
        case .invalidResponse: return "The response was not valid."
        }
    }
}

public protocol OutboxStore: Sendable {
    func activate(fence: IdentityFence, now: Date) async throws
    func enqueue(_ descriptor: MutationDescriptor, fence: IdentityFence, now: Date) async throws -> QueuedMutation
    func entries(fence: IdentityFence) async throws -> [QueuedMutation]
    func fencedEntries() async throws -> [QueuedMutation]
    func claim(fence: IdentityFence, now: Date) async throws -> QueuedMutation?
    func acknowledge(id: UUID, fence: IdentityFence, response: APIHTTPResult, now: Date) async throws
    func retry(id: UUID, fence: IdentityFence, message: String, now: Date) async throws
    func fail(id: UUID, fence: IdentityFence, status: Int?, message: String, now: Date) async throws
}

public enum ReplayEvent: Equatable, Sendable {
    case acknowledged
    case retryScheduled
    case durableFailure
    case authenticationExpired
    case idle
}

public struct OutboxCoordinator: Sendable {
    private let store: any OutboxStore
    private let transport: any MutationTransport
    private let retryPolicy: RetryPolicy

    public init(store: any OutboxStore, transport: any MutationTransport,
                retryPolicy: RetryPolicy = RetryPolicy()) {
        self.store = store
        self.transport = transport
        self.retryPolicy = retryPolicy
    }

    /// Claims and replays only the oldest item in the current origin/identity fence.
    /// A failed or backed-off head item therefore cannot be overtaken.
    public func replayOne(fence: IdentityFence, token: String) async -> ReplayEvent {
        guard !fence.origin.isEmpty, !fence.username.isEmpty else { return .authenticationExpired }
        let now = retryPolicy.now()
        guard let mutation = try? await store.claim(fence: fence, now: now) else { return .idle }
        guard !mutation.bodyJSON.isEmpty else {
            try? await store.fail(id: mutation.id, fence: fence, status: nil,
                                  message: "Queued payload is invalid.", now: retryPolicy.now())
            return .durableFailure
        }
        do {
            let response = try await transport.send(mutation, token: token)
            switch ReplayClassifier.classify(response, method: mutation.method) {
            case .acknowledged:
                try? await store.acknowledge(id: mutation.id, fence: fence,
                                             response: response, now: retryPolicy.now())
                return .acknowledged
            case .authenticationExpired:
                try? await store.retry(id: mutation.id, fence: fence,
                                       message: "Sign in again to resume replay.", now: retryPolicy.now())
                return .authenticationExpired
            case .retry:
                try? await store.retry(id: mutation.id, fence: fence,
                                       message: response.detail.isEmpty ? "Connection temporarily unavailable." : response.detail,
                                       now: retryPolicy.now())
                return .retryScheduled
            case .failed:
                try? await store.fail(id: mutation.id, fence: fence, status: response.status,
                                      message: response.detail.isEmpty ? "This change was not accepted." : response.detail,
                                      now: retryPolicy.now())
                return .durableFailure
            }
        } catch MutationTransportError.unauthorized {
            try? await store.retry(id: mutation.id, fence: fence,
                                   message: "Sign in again to resume replay.", now: retryPolicy.now())
            return .authenticationExpired
        } catch {
            try? await store.retry(id: mutation.id, fence: fence,
                                   message: error.localizedDescription, now: retryPolicy.now())
            return .retryScheduled
        }
    }
}
