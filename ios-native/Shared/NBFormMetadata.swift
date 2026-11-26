import Foundation

public enum FormFieldKind: String, Sendable {
    case text
    case multiline
    case number
    case integer
    case date
    case time
    case email
    case phone
    case toggle
    case picker
    case student
    case course
    case permissions
}

public struct FormField: Identifiable, Equatable, Sendable {
    public let key: String
    public let labelKey: String
    public let kind: FormFieldKind
    public let required: Bool
    public let options: [String]
    public let readOnly: Bool
    public let sensitive: Bool
    public let money: Bool

    public init(key: String, labelKey: String? = nil, kind: FormFieldKind = .text,
                required: Bool = false, options: [String] = [], readOnly: Bool = false,
                sensitive: Bool = false, money: Bool = false) {
        self.key = key
        self.labelKey = labelKey ?? "field.\(key)"
        self.kind = kind
        self.required = required
        self.options = options
        self.readOnly = readOnly
        self.sensitive = sensitive
        self.money = money
    }
}

public struct EntityMetadata: Identifiable, Equatable, Sendable {
    public let id: String
    public let titleKey: String
    public let schemaName: String
    public let updateSchemaName: String?
    public let table: String?
    public let createPath: String
    public let updatePathTemplate: String?
    public let titleKeyPath: String
    public let subtitleKeyPaths: [String]
    public let listFieldKeys: [String]
    public let fields: [FormField]
    public let supportsCreate: Bool
    public let supportsUpdate: Bool
    public let createFieldKeys: Set<String>
    public let updateFieldKeys: Set<String>

    public init(id: String, titleKey: String, schemaName: String, updateSchemaName: String? = nil,
                table: String? = nil, createPath: String, updatePathTemplate: String? = nil,
                titleKeyPath: String = "name", subtitleKeyPaths: [String] = [],
                listFieldKeys: [String] = [], fields: [FormField], supportsCreate: Bool = true,
                supportsUpdate: Bool = true, createFieldKeys: Set<String>? = nil,
                updateFieldKeys: Set<String>? = nil) {
        self.id = id
        self.titleKey = titleKey
        self.schemaName = schemaName
        self.updateSchemaName = updateSchemaName
        self.table = table
        self.createPath = createPath
        self.updatePathTemplate = updatePathTemplate
        self.titleKeyPath = titleKeyPath
        self.subtitleKeyPaths = subtitleKeyPaths
        self.listFieldKeys = listFieldKeys
        let safeFields = withIssuedByLast(fields)
        self.fields = safeFields
        let writable = Set(safeFields.filter { !$0.readOnly }.map(\.key))
        self.supportsCreate = supportsCreate && !createPath.isEmpty
        self.supportsUpdate = supportsUpdate && updatePathTemplate != nil
        self.createFieldKeys = createFieldKeys.map { $0.intersection(writable) } ?? writable
        self.updateFieldKeys = updateFieldKeys.map { $0.intersection(writable) } ?? writable
    }

    private func withIssuedByLast(_ fields: [FormField]) -> [FormField] {
        var result = fields.filter { !["issued_by", "created_at", "updated_at", "id", "created_by"].contains($0.key) }
        result.append(FormField(key: "issued_by", kind: .text, readOnly: true))
        return result
    }

    public func fieldsFor(editing: Bool) -> [FormField] {
        let allowed = editing ? updateFieldKeys : createFieldKeys
        return fields.filter { !$0.readOnly && allowed.contains($0.key) }
    }

    public func updatePath(id: Int) -> String? {
        updatePathTemplate?.replacingOccurrences(of: "{id}", with: String(id))
    }
}

public enum BuiltInMetadata {
    private static let paymentMethods = ["Cash", "Bank Transfer", "Digital Payment", "Cheque", "Other"]
    private static let activeStatus = ["Active", "Inactive"]
    private static let presentStatus = ["Present", "Absent", "Leave"]

    public static let courses = EntityMetadata(
        id: "courses", titleKey: "courses.title", schemaName: "CourseCreateRequest",
        updateSchemaName: "CourseUpdateRequest", createPath: "/api/courses",
        updatePathTemplate: "/api/courses/{id}", titleKeyPath: "name",
        subtitleKeyPaths: ["type", "duration_days"], listFieldKeys: ["fee", "enrolled", "due_total"],
        fields: [
            FormField(key: "name", required: true),
            FormField(key: "type"),
            FormField(key: "duration_days", kind: .integer, required: true),
            FormField(key: "fee", kind: .number, required: true, money: true),
            FormField(key: "description", kind: .multiline),
            FormField(key: "active", kind: .toggle)
        ])

    public static let services = EntityMetadata(
        id: "services", titleKey: "services.title", schemaName: "dict", table: "services",
        createPath: "/api/records/services", updatePathTemplate: "/api/records/services/{id}",
        titleKeyPath: "name", subtitleKeyPaths: ["type", "duration_days"],
        listFieldKeys: ["price_per_day", "total_price", "active"],
        fields: [
            FormField(key: "name", required: true),
            FormField(key: "type"),
            FormField(key: "duration_days", kind: .integer, required: true),
            FormField(key: "price_per_day", kind: .number, required: true, money: true),
            FormField(key: "total_price", kind: .number, money: true),
            FormField(key: "description", kind: .multiline),
            FormField(key: "active", kind: .toggle)
        ])

    public static let inquiries = EntityMetadata(
        id: "inquiries", titleKey: "inquiries.title", schemaName: "dict", table: "inquiries",
        createPath: "/api/records/inquiries", updatePathTemplate: "/api/records/inquiries/{id}",
        titleKeyPath: "name", subtitleKeyPaths: ["phone", "interested_course", "status"],
        listFieldKeys: ["status", "follow_up_date"],
        fields: [
            FormField(key: "name", required: true),
            FormField(key: "phone", kind: .phone, required: true),
            FormField(key: "email", kind: .email),
            FormField(key: "address", kind: .multiline),
            FormField(key: "interested_course"),
            FormField(key: "source"),
            FormField(key: "status", kind: .picker, options: ["New", "Follow-up", "Joined", "Lost"]),
            FormField(key: "follow_up_date", kind: .date),
            FormField(key: "notes", kind: .multiline)
        ])

    public static let assets = EntityMetadata(
        id: "assets", titleKey: "assets.title", schemaName: "dict", table: "assets",
        createPath: "/api/records/assets", updatePathTemplate: "/api/records/assets/{id}",
        titleKeyPath: "name", subtitleKeyPaths: ["asset_no", "category", "status"],
        listFieldKeys: ["cost", "purchase_date"],
        fields: [
            FormField(key: "asset_no"), FormField(key: "name", required: true),
            FormField(key: "category"), FormField(key: "purchase_date", kind: .date),
            FormField(key: "cost", kind: .number, money: true),
            FormField(key: "status", kind: .picker, options: ["Active", "Inactive", "Under Repair", "Disposed"]),
            FormField(key: "notes", kind: .multiline)
        ])

    public static let instructors = EntityMetadata(
        id: "instructors", titleKey: "instructors.title", schemaName: "InstructorCreateRequest", table: "instructors",
        createPath: "/api/instructors", updatePathTemplate: "/api/records/instructors/{id}",
        titleKeyPath: "name", subtitleKeyPaths: ["phone", "license_no"], listFieldKeys: ["salary", "status"],
        fields: [
            FormField(key: "name", required: true), FormField(key: "license_no"),
            FormField(key: "phone", kind: .phone, required: true),
            FormField(key: "salary", kind: .number, money: true),
            FormField(key: "email", kind: .email),
            FormField(key: "status", kind: .picker, options: activeStatus)
        ], createFieldKeys: ["name", "license_no", "phone", "salary", "email"])

    public static let employees = EntityMetadata(
        id: "employees", titleKey: "employees.title", schemaName: "EmployeeCreateRequest", table: "employees",
        createPath: "/api/employees", updatePathTemplate: "/api/records/employees/{id}",
        titleKeyPath: "name", subtitleKeyPaths: ["role", "phone"], listFieldKeys: ["salary", "join_date", "status"],
        fields: [
            FormField(key: "name", required: true), FormField(key: "role"),
            FormField(key: "phone", kind: .phone),
            FormField(key: "salary", kind: .number, money: true),
            FormField(key: "join_date", kind: .date),
            FormField(key: "status", kind: .picker, options: activeStatus)
        ], createFieldKeys: ["name", "role", "phone", "salary", "join_date"])

    public static let vehicles = EntityMetadata(
        id: "vehicles", titleKey: "vehicles.title", schemaName: "VehicleCreateRequest", table: "vehicles",
        createPath: "/api/vehicles", updatePathTemplate: "/api/records/vehicles/{id}",
        titleKeyPath: "reg_no", subtitleKeyPaths: ["type", "model", "status"],
        listFieldKeys: ["insurance_date", "fitness_date"],
        fields: [
            FormField(key: "reg_no", required: true), FormField(key: "type"), FormField(key: "model"),
            FormField(key: "insurance_date", kind: .date), FormField(key: "fitness_date", kind: .date),
            FormField(key: "status", kind: .picker, options: ["Available", "In Use", "Maintenance", "Unavailable"]),
            FormField(key: "notes", kind: .multiline)
        ])

    public static let inventory = EntityMetadata(
        id: "inventory", titleKey: "inventory.title", schemaName: "InventoryCreateRequest", table: "inventory",
        createPath: "/api/inventory", updatePathTemplate: "/api/records/inventory/{id}",
        titleKeyPath: "item", subtitleKeyPaths: ["category", "supplier"], listFieldKeys: ["quantity", "unit_price", "min_stock"],
        fields: [
            FormField(key: "item", required: true), FormField(key: "category"),
            FormField(key: "quantity", kind: .integer, required: true),
            FormField(key: "unit_price", kind: .number, money: true), FormField(key: "supplier"),
            FormField(key: "min_stock", kind: .integer)
        ])

    public static let expenses = EntityMetadata(
        id: "expenses", titleKey: "expenses.title", schemaName: "ExpenseCreateRequest", table: "expenses",
        createPath: "/api/expenses", updatePathTemplate: "/api/records/expenses/{id}",
        titleKeyPath: "category", subtitleKeyPaths: ["vendor", "date"],
        listFieldKeys: ["amount", "method", "status"],
        fields: [
            FormField(key: "category", required: true),
            FormField(key: "amount", kind: .number, required: true, money: true),
            FormField(key: "date", kind: .date, required: true),
            FormField(key: "vendor"),
            FormField(key: "method", kind: .picker, options: paymentMethods),
            FormField(key: "status", kind: .picker, options: ["Posted", "Pending", "Cancelled"]),
            FormField(key: "description", kind: .multiline)
        ], createFieldKeys: ["category", "amount", "date", "vendor", "method", "description"])

    public static let incomes = EntityMetadata(
        id: "incomes", titleKey: "incomes.title", schemaName: "IncomeCreateRequest", table: "incomes",
        createPath: "/api/incomes", updatePathTemplate: "/api/records/incomes/{id}",
        titleKeyPath: "category", subtitleKeyPaths: ["source", "date"], listFieldKeys: ["amount", "method", "status"],
        fields: [
            FormField(key: "category", required: true),
            FormField(key: "amount", kind: .number, required: true, money: true),
            FormField(key: "date", kind: .date, required: true),
            FormField(key: "source"), FormField(key: "method", kind: .picker, options: paymentMethods),
            FormField(key: "status", kind: .picker, options: ["Posted", "Pending", "Cancelled"]),
            FormField(key: "description", kind: .multiline)
        ], createFieldKeys: ["category", "amount", "date", "source", "method", "description"])

    public static let attendance = EntityMetadata(
        id: "attendance", titleKey: "attendance.title", schemaName: "AttendanceCreateRequest", table: "attendance",
        createPath: "/api/attendance", updatePathTemplate: "/api/records/attendance/{id}",
        titleKeyPath: "student_name", subtitleKeyPaths: ["date", "status"], listFieldKeys: ["check_in", "check_out"],
        fields: [
            FormField(key: "student_id", kind: .student, required: true),
            FormField(key: "course_id", kind: .course),
            FormField(key: "date", kind: .date, required: true),
            FormField(key: "status", kind: .picker, options: presentStatus),
            FormField(key: "check_in", kind: .time), FormField(key: "check_out", kind: .time),
            FormField(key: "notes", kind: .multiline)
        ])

    public static let staffAttendance = EntityMetadata(
        id: "staff_attendance", titleKey: "staff_attendance.title", schemaName: "dict", table: "staff_attendance",
        createPath: "/api/records/staff_attendance", updatePathTemplate: "/api/records/staff_attendance/{id}",
        titleKeyPath: "staff_name", subtitleKeyPaths: ["date", "status"], listFieldKeys: ["check_in", "check_out"],
        fields: [
            FormField(key: "user_id", kind: .integer), FormField(key: "staff_name", required: true),
            FormField(key: "date", kind: .date, required: true),
            FormField(key: "status", kind: .picker, options: presentStatus),
            FormField(key: "check_in", kind: .time), FormField(key: "check_out", kind: .time),
            FormField(key: "notes", kind: .multiline)
        ], createFieldKeys: ["staff_name", "date", "status", "check_in", "check_out", "notes"])

    public static let schedules = EntityMetadata(
        id: "scheduling", titleKey: "schedules.title", schemaName: "SchedulingCreateRequest", table: "scheduling",
        createPath: "/api/scheduling", updatePathTemplate: "/api/records/scheduling/{id}",
        titleKeyPath: "student_name", subtitleKeyPaths: ["date", "time"], listFieldKeys: ["type", "status"],
        fields: [
            FormField(key: "student_id", kind: .student, required: true),
            FormField(key: "instructor_id", kind: .integer),
            FormField(key: "vehicle_id", kind: .integer),
            FormField(key: "date", kind: .date, required: true),
            FormField(key: "time", kind: .time, required: true),
            FormField(key: "type", kind: .picker, options: ["Driving", "Theory", "Practice", "Test"]),
            FormField(key: "status", kind: .picker, options: ["Scheduled", "Completed", "Cancelled"]),
            FormField(key: "notes", kind: .multiline)
        ])

    public static let licenseTests = EntityMetadata(
        id: "license_tests", titleKey: "license_tests.title", schemaName: "LicenseTestCreateRequest", table: "license_tests",
        createPath: "/api/license_tests", updatePathTemplate: "/api/records/license_tests/{id}",
        titleKeyPath: "student_name", subtitleKeyPaths: ["test_type", "date"], listFieldKeys: ["result", "score"],
        fields: [
            FormField(key: "student_id", kind: .student, required: true),
            FormField(key: "test_type", required: true), FormField(key: "date", kind: .date, required: true),
            FormField(key: "result", kind: .picker, options: ["Pending", "Passed", "Failed"]),
            FormField(key: "score", kind: .number), FormField(key: "notes", kind: .multiline)
        ])

    public static let certificates = EntityMetadata(
        id: "certificates", titleKey: "certificates.title", schemaName: "CertificateCreateRequest", table: "certificates",
        createPath: "/api/certificates", updatePathTemplate: "/api/records/certificates/{id}",
        titleKeyPath: "cert_no", subtitleKeyPaths: ["student_name", "type"], listFieldKeys: ["issue_date"],
        fields: [
            FormField(key: "student_id", kind: .student, required: true),
            FormField(key: "type", required: true), FormField(key: "issue_date", kind: .date, required: true),
            FormField(key: "cert_no")
        ])

    public static let enrollments = EntityMetadata(
        id: "enrollments", titleKey: "enrollments.title", schemaName: "EnrollmentCreateRequest",
        createPath: "/api/enrollments", updatePathTemplate: "/api/enrollments/{id}",
        titleKeyPath: "student_name", subtitleKeyPaths: ["course_name", "status"],
        listFieldKeys: ["total_fee", "deposit", "balance"],
        fields: [
            FormField(key: "student_id", kind: .student, required: true),
            FormField(key: "course_id", kind: .course, required: true),
            FormField(key: "start_date", kind: .date, required: true), FormField(key: "end_date", kind: .date),
            FormField(key: "status", kind: .picker, options: ["Active", "Completed", "Cancelled", "On Hold"]),
            FormField(key: "fee", kind: .number, money: true), FormField(key: "discount", kind: .number, money: true),
            FormField(key: "deposit", kind: .number, money: true)
        ], updateFieldKeys: ["course_id", "start_date", "end_date", "status", "fee", "discount"])

    public static let notifications = EntityMetadata(
        id: "notifications", titleKey: "notifications.title", schemaName: "dict", table: "notifications",
        createPath: "/api/records/notifications", updatePathTemplate: "/api/records/notifications/{id}",
        titleKeyPath: "message", subtitleKeyPaths: ["type", "date"], listFieldKeys: ["read"],
        fields: [
            FormField(key: "message", kind: .multiline, required: true), FormField(key: "type"),
            FormField(key: "date", kind: .date, required: true), FormField(key: "read", kind: .toggle)
        ])

    public static let users = EntityMetadata(
        id: "users", titleKey: "users.title", schemaName: "StaffCreateRequest", updateSchemaName: "StaffUpdateRequest",
        createPath: "/api/users", updatePathTemplate: "/api/users/{id}", titleKeyPath: "full_name",
        subtitleKeyPaths: ["username", "role"], listFieldKeys: ["active", "last_login"],
        fields: [
            FormField(key: "username", required: true),
            FormField(key: "password", kind: .text, required: true, sensitive: true),
            FormField(key: "full_name", required: true),
            FormField(key: "role", kind: .picker, options: ["Staff", "Admin"]),
            FormField(key: "permissions", kind: .permissions),
            FormField(key: "blur_dashboard", kind: .toggle),
            FormField(key: "active", kind: .toggle)
        ], updateFieldKeys: ["full_name", "role", "permissions", "blur_dashboard", "active"])

    public static let auditLog = EntityMetadata(
        id: "audit_log", titleKey: "audit_log.title", schemaName: "dict", table: "audit_log",
        createPath: "", updatePathTemplate: nil, titleKeyPath: "action",
        subtitleKeyPaths: ["timestamp", "user"], listFieldKeys: ["details"],
        fields: [
            FormField(key: "user"), FormField(key: "action"), FormField(key: "timestamp"), FormField(key: "details")
        ], supportsCreate: false, supportsUpdate: false)

    public static let permissionKeys = [
        "dashboard", "students", "admissions", "courses", "services", "payments", "billing",
        "expenses", "incomes", "debtors", "attendance", "schedule", "staff", "tests", "certificates",
        "instructors", "vehicles", "employees", "inventory", "assets", "inquiries", "notifications",
        "reports", "statement", "enrollments"
    ]

    public static let all: [EntityMetadata] = [
        courses, services, inquiries, assets, instructors, employees, vehicles, inventory,
        expenses, incomes, attendance, staffAttendance, schedules, licenseTests, certificates,
        enrollments, notifications, users, auditLog
    ]

    public static func forSection(_ section: ERPSection) -> EntityMetadata? {
        switch section {
        case .courses: return courses
        case .services: return services
        case .inquiries: return inquiries
        case .assets: return assets
        case .instructors: return instructors
        case .employees: return employees
        case .vehicles: return vehicles
        case .inventory: return inventory
        case .expenses: return expenses
        case .incomes: return incomes
        case .attendance: return attendance
        case .staffAttendance: return staffAttendance
        case .schedules: return schedules
        case .licenseTests: return licenseTests
        case .certificates: return certificates
        case .enrollments: return enrollments
        case .notifications: return notifications
        case .users: return users
        case .auditLog: return auditLog
        default: return nil
        }
    }
}

public enum OpenAPIMetadataParser {
    /// Merges OpenAPI/Pydantic properties over a safe built-in record allowlist.
    /// `/api/records` has a generic object body, so the fallback fields remain essential.
    public static func merge(_ data: Data, metadata: EntityMetadata) -> EntityMetadata {
        guard let root = try? JSONValue.decodeData(data), let schemas = root["components"]?["schemas"]?.objectValue,
              let schema = schemas[metadata.schemaName]?.objectValue,
              let properties = schema["properties"]?.objectValue else { return metadata }
        let required = Set(schema["required"]?.arrayValue?.compactMap(\.stringValue) ?? [])
        // OpenAPI can enhance built-in types and required flags, but generic record
        // schemas must never expand the native write allowlist.
        let fields = metadata.fields.filter { $0.key != "issued_by" }.map { field in
            guard let property = properties[field.key]?.objectValue else { return field }
            return enhance(field, property: property, required: required.contains(field.key))
        }
        return EntityMetadata(id: metadata.id, titleKey: metadata.titleKey,
                              schemaName: metadata.schemaName, updateSchemaName: metadata.updateSchemaName,
                              table: metadata.table, createPath: metadata.createPath,
                              updatePathTemplate: metadata.updatePathTemplate,
                              titleKeyPath: metadata.titleKeyPath, subtitleKeyPaths: metadata.subtitleKeyPaths,
                              listFieldKeys: metadata.listFieldKeys, fields: fields,
                              supportsCreate: metadata.supportsCreate, supportsUpdate: metadata.supportsUpdate,
                              createFieldKeys: metadata.createFieldKeys, updateFieldKeys: metadata.updateFieldKeys)
    }

    private static func enhance(_ field: FormField, property: [String: JSONValue], required: Bool) -> FormField {
        let type = property["type"]?.stringValue ?? ""
        let format = property["format"]?.stringValue ?? ""
        let options = property["enum"]?.arrayValue?.compactMap(\.stringValue) ?? field.options
        let kind: FormFieldKind
        switch (type, format) {
        case _ where field.kind == .toggle: kind = .toggle
        case ("boolean", _): kind = .toggle
        case ("integer", _): kind = field.kind == .student || field.kind == .course ? field.kind : .integer
        case ("number", _): kind = .number
        case ("string", "date"): kind = .date
        case ("string", "date-time"): kind = .text
        case ("string", "time"): kind = .time
        case ("string", "email"): kind = .email
        case ("object", _) where field.key == "permissions": kind = .permissions
        case ("array", _): kind = .text
        default: kind = field.kind
        }
        return FormField(key: field.key, labelKey: field.labelKey, kind: kind,
                         required: required || field.required, options: options,
                         readOnly: field.readOnly, sensitive: field.sensitive, money: field.money)
    }
}

/// Course rows are authoritative catalogue identities, not free-form records.
/// Tombstones remain readable history but can never be selected for new work.
public enum CoursePackagePolicy {
    public static func isSelectable(_ record: [String: JSONValue]) -> Bool {
        if let selectable = record["selectable"]?.boolValue { return selectable }
        return record.bool("active") && !record.bool("deleted")
    }

    public static func selectableRecords(_ records: [[String: JSONValue]]) -> [[String: JSONValue]] {
        records.filter { $0.int("id") > 0 && isSelectable($0) }
    }

    public static func referenceRecords(_ records: [[String: JSONValue]], selectedID: Int) -> [[String: JSONValue]] {
        records.filter { record in
            let id = record.int("id")
            return id > 0 && (isSelectable(record) || id == selectedID)
        }
    }

    public static func selectedRecord(id: Int, records: [[String: JSONValue]]) -> [String: JSONValue]? {
        selectableRecords(records).first { $0.int("id") == id }
    }

    public static func createPayload(selected: [String: JSONValue], values: [String: JSONValue]) -> [String: JSONValue]? {
        let name = selected.string("name").trimmingCharacters(in: .whitespacesAndNewlines)
        let type = selected.string("type").trimmingCharacters(in: .whitespacesAndNewlines)
        guard isSelectable(selected), selected.int("id") > 0, !name.isEmpty, !type.isEmpty,
              let duration = selected["duration_days"]?.intValue, (1...3650).contains(duration) else { return nil }
        var result = FormPayload.payload(fields: BuiltInMetadata.courses.fieldsFor(editing: false), values: values)
        // A POST may restore only an exact selectable catalogue identity. Never
        // send a user-edited name, retired type, or custom duration as identity.
        result["name"] = .string(selected.string("name"))
        result["type"] = .string(selected.string("type"))
        result["duration_days"] = .number(Double(duration))
        return result
    }

    public static func updatePayload(record: [String: JSONValue], values: [String: JSONValue]) -> [String: JSONValue]? {
        guard record.int("id") > 0, !record.bool("deleted") else { return nil }
        var result = FormPayload.payload(fields: BuiltInMetadata.courses.fieldsFor(editing: true), values: values)
        // Existing packages retain their canonical name/type. Duration remains
        // a free whole-day value and is validated by FormPayload before queuing.
        result.removeValue(forKey: "name")
        result.removeValue(forKey: "type")
        result.removeValue(forKey: "issued_by")
        return result
    }
}

public enum FormPayload {
    public static func invalidNumericFields(fields: [FormField], values: [String: JSONValue]) -> [String] {
        fields.filter { field in
            guard !field.readOnly, let value = values[field.key],
                  let text = value.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return false }
            switch field.kind {
            case .number:
                let cleaned = text.replacingOccurrences(of: ",", with: "")
                    .replacingOccurrences(of: "रु", with: "")
                    .replacingOccurrences(of: "Rs.", with: "", options: .caseInsensitive)
                guard let decimal = Decimal(string: cleaned, locale: Locale(identifier: "en_US_POSIX")),
                      NSDecimalNumber(decimal: decimal).doubleValue.isFinite else { return true }
                return field.money && decimal < 0
            case .integer:
                guard let numeric = value.doubleValue, numeric.isFinite,
                      numeric.rounded() == numeric, let number = Int(exactly: numeric) else { return true }
                if field.key == "duration_days" { return !(1...3650).contains(number) }
                return number < 0
            case .student, .course:
                guard let numeric = value.doubleValue, numeric.isFinite,
                      numeric.rounded() == numeric, let number = Int(exactly: numeric) else { return true }
                return number <= 0
            default:
                return false
            }
        }.map(\.key)
    }

    public static func missingRequired(fields: [FormField], values: [String: JSONValue]) -> [String] {
        fields.filter { field in
            guard field.required, !field.readOnly else { return false }
            switch field.kind {
            case .toggle: return false
            default:
                let value = values[field.key]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                return value.isEmpty
            }
        }.map(\.key)
    }

    public static func payload(fields: [FormField], values: [String: JSONValue]) -> [String: JSONValue] {
        var result: [String: JSONValue] = [:]
        for field in fields where !field.readOnly {
            guard let value = values[field.key] else { continue }
            if case .string(let text) = value, text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                continue
            }
            switch field.kind {
            case .number:
                let cleaned = value.stringValue?.replacingOccurrences(of: ",", with: "")
                    .replacingOccurrences(of: "रु", with: "")
                    .replacingOccurrences(of: "Rs.", with: "", options: .caseInsensitive)
                if let text = cleaned ?? value.stringValue,
                   let decimal = Decimal(string: text, locale: Locale(identifier: "en_US_POSIX")),
                   NSDecimalNumber(decimal: decimal).doubleValue.isFinite {
                    result[field.key] = NBFinancials.jsonNumber(decimal)
                } else if let number = value.doubleValue, number.isFinite {
                    result[field.key] = .number(number)
                }
            case .integer, .student, .course:
                if let number = value.intValue { result[field.key] = .number(Double(number)) }
            default:
                result[field.key] = value
            }
        }
        return result
    }
}

/// Native plain-text output shared by detail, statement, and report screens.
/// Notes/descriptions are intentionally excluded and attribution is always last.
public enum NativeExport {
    private static let omittedKeys: Set<String> = ["notes", "description"]

    public static func summaryText(title: String, entries: [(label: String, value: String)],
                                   issuedBy: String, language: AppLanguage = .english) -> String {
        var lines = [title]
        for entry in entries where !entry.value.isEmpty {
            lines.append("\(entry.label): \(entry.value)")
        }
        lines.append("\(L10n.string("common.issued_by", language: language)): \(issuedBy.isEmpty ? "—" : issuedBy)")
        return lines.joined(separator: "\n")
    }

    public static func recordText(title: String, metadata: EntityMetadata,
                                  record: [String: JSONValue], issuedBy: String? = nil,
                                  language: AppLanguage = .english) -> String {
        let entries = metadata.fields.compactMap { field -> (label: String, value: String)? in
            guard field.key != "issued_by", !omittedKeys.contains(field.key.lowercased()),
                  let value = record[field.key], !isBlank(value) else { return nil }
            return (L10n.string(field.labelKey, language: language), display(value, field: field, language: language))
        }
        return summaryText(title: title, entries: entries,
                           issuedBy: issuedBy ?? record.string("issued_by"), language: language)
    }

    private static func isBlank(_ value: JSONValue) -> Bool {
        if case .string(let text) = value { return text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        if case .null = value { return true }
        return false
    }

    private static func display(_ value: JSONValue, field: FormField, language: AppLanguage) -> String {
        if field.money { return MoneyFormatter.string(NBFinancials.decimal(value), language: language) }
        if let boolean = value.boolValue {
            return L10n.string(boolean ? "common.yes" : "common.no", language: language)
        }
        if case .string(let text) = value { return text }
        if case .number(let number) = value { return String(number) }
        if let data = try? JSONEncoder().encode(value), let text = String(data: data, encoding: .utf8) { return text }
        return ""
    }
}
