import Foundation
import XCTest
@testable import NBProtocol

final class NBFormMetadataTests: XCTestCase {
    func testIssuedByIsLastAndReadOnlyInEveryDynamicForm() throws {
        for metadata in [BuiltInMetadata.courses, BuiltInMetadata.expenses, BuiltInMetadata.schedules, BuiltInMetadata.users] {
            XCTAssertEqual(metadata.fields.last?.key, "issued_by")
            XCTAssertTrue(metadata.fields.last?.readOnly == true)
        }
    }

    func testOpenAPIAddsTypesAndRequiredFlagsWithoutAddingRecordWriteFields() throws {
        let document = """
        {"components":{"schemas":{"ExpenseCreateRequest":{"required":["category","amount"],
        "properties":{"category":{"type":"string"},"amount":{"type":"number"},"admin_only":{"type":"boolean"}}}}}}
        """
        let merged = OpenAPIMetadataParser.merge(Data(document.utf8), metadata: BuiltInMetadata.expenses)
        XCTAssertTrue(merged.fields.first { $0.key == "amount" }?.required == true)
        XCTAssertEqual(merged.fields.first { $0.key == "amount" }?.kind, .number)
        XCTAssertFalse(merged.fields.contains { $0.key == "admin_only" })
    }

    func testPayloadExcludesReadOnlyAndEmptyOptionalFields() throws {
        let fields = BuiltInMetadata.expenses.fields
        let payload = FormPayload.payload(fields: fields, values: [
            "category": .string("Fuel"),
            "amount": .string("1250.50"),
            "vendor": .string(""),
            "issued_by": .string("Client supplied")
        ])
        XCTAssertEqual(payload["amount"], .number(1250.5))
        XCTAssertNil(payload["issued_by"])
        XCTAssertNil(payload["vendor"])
    }

    func testAllTwentyEightMobileBusinessModulesArePresentInOrder() {
        let expected = [
            "statement", "revenue", "profit", "search", "courses", "services", "students", "inquiries",
            "debtors", "enrollments", "payments", "invoices", "expenses", "incomes", "attendance",
            "staff_attendance", "scheduling", "license_tests", "certificates", "instructors", "vehicles",
            "employees", "inventory", "assets", "reports", "notifications", "users", "audit_log"
        ]
        XCTAssertEqual(ERPSection.businessSections.count, 28)
        XCTAssertEqual(ERPSection.allCases.count, 32)
        XCTAssertEqual(ERPSection.businessSections.compactMap(\.mobileModuleID), expected)
        XCTAssertEqual(Set(ERPSection.businessSections.compactMap(\.mobileModuleID)).count, 28)
    }

    func testNavigationGroupsCoverEverySectionExactlyOnce() {
        let grouped = ERPSection.navigationGroups.flatMap(\.sections)
        XCTAssertEqual(grouped.count, ERPSection.allCases.count)
        XCTAssertEqual(Set(grouped), Set(ERPSection.allCases))
        for group in ERPSection.navigationGroups {
            XCTAssertTrue(group.sections.allSatisfy { $0.navigationGroupKey == group.key })
        }
    }

    func testMobileVisibilityAndAdministratorOnlyModules() {
        let nobody = user(permissions: [:])
        let admin = user(role: "Admin", permissions: [:])
        for section in ERPSection.businessSections {
            XCTAssertFalse(section.isVisible(to: nobody), section.rawValue)
            XCTAssertTrue(section.isVisible(to: admin), section.rawValue)
        }
        XCTAssertFalse(ERPSection.users.isVisible(to: user(permissions: ["users": true])))
        XCTAssertFalse(ERPSection.auditLog.isVisible(to: user(permissions: ["audit_log": true])))
        for section in ERPSection.businessSections where section.navigationPermission != "__admin__" {
            let permission = section.navigationPermission!
            XCTAssertTrue(section.isVisible(to: user(permissions: [permission: true])), section.rawValue)
        }
        XCTAssertTrue(ERPSection.outbox.isVisible(to: nobody))
        XCTAssertTrue(ERPSection.settings.isVisible(to: nobody))
        XCTAssertEqual(ERPSection.statement.readPermissions, ["statement", "reports", "payments"])
        XCTAssertEqual(ERPSection.payments.readPermissions, ["payments", "statement", "reports"])
        XCTAssertEqual(ERPSection.billing.readPermissions, ["billing", "statement", "reports"])
        XCTAssertEqual(ERPSection.debtors.readPermissions, ["debtors", "payments", "students"])
    }

    func testWritePermissionsMatchMobileAndNativeFinanceRules() {
        let expected: [ERPSection: [String]] = [
            .students: ["students", "admissions"], .enrollments: ["enrollments", "students"],
            .payments: ["payments"], .billing: ["billing"], .users: ["__admin__"],
            .courses: ["courses"], .services: ["services"], .inquiries: ["inquiries"],
            .expenses: ["expenses"], .incomes: ["incomes"], .attendance: ["attendance"],
            .staffAttendance: ["staff"], .schedules: ["schedule"], .licenseTests: ["tests"],
            .certificates: ["certificates"], .instructors: ["instructors"], .vehicles: ["vehicles"],
            .employees: ["employees"], .inventory: ["inventory"], .assets: ["assets"],
            .notifications: ["notifications"]
        ]
        for (section, permissions) in expected {
            XCTAssertEqual(section.writePermissions, permissions, section.rawValue)
            XCTAssertTrue(section.canWrite(as: user(role: "Admin", permissions: [:])), section.rawValue)
            if permissions == ["__admin__"] {
                XCTAssertFalse(section.canWrite(as: user(permissions: [section.navigationPermission ?? "users": true])), section.rawValue)
            } else {
                XCTAssertTrue(section.canWrite(as: user(permissions: [permissions[0]: true])), section.rawValue)
            }
        }
        XCTAssertTrue(ERPSection.enrollments.canWrite(as: user(permissions: ["students": true])))
        XCTAssertTrue(ERPSection.students.canWrite(as: user(permissions: ["admissions": true])))
        XCTAssertFalse(ERPSection.statement.canWrite(as: user(role: "Admin", permissions: [:])))
        XCTAssertFalse(ERPSection.reports.canWrite(as: user(role: "Admin", permissions: [:])))
    }

    func testEndpointsAndRecordTablesMatchServerContract() {
        let tables: [ERPSection: String] = [
            .billing: "billing", .expenses: "expenses", .incomes: "incomes", .attendance: "attendance",
            .staffAttendance: "staff_attendance", .schedules: "scheduling", .licenseTests: "license_tests",
            .certificates: "certificates", .instructors: "instructors", .vehicles: "vehicles",
            .employees: "employees", .inventory: "inventory", .assets: "assets", .inquiries: "inquiries",
            .notifications: "notifications", .services: "services", .users: "users", .auditLog: "audit_log"
        ]
        for (section, table) in tables {
            XCTAssertEqual(section.recordTable, table, section.rawValue)
            XCTAssertEqual(section.endpoint?.responseKey, section == .users ? "users" : "records", section.rawValue)
            XCTAssertTrue(section.endpoint?.path.contains("table=\(table)") == true || section == .users, section.rawValue)
        }
        XCTAssertEqual(ERPSection.statement.endpoint?.path, "/api/statement")
        XCTAssertEqual(ERPSection.revenue.endpoint?.path, "/api/statement")
        XCTAssertEqual(ERPSection.profit.endpoint?.path, "/api/statement")
        XCTAssertEqual(ERPSection.reports.endpoint?.path, "/api/reports/summary")
        XCTAssertEqual(ERPSection.debtors.endpoint, ERPEndpoint(path: "/api/debtors", responseKey: "debtors"))
        XCTAssertEqual(ERPSection.enrollments.endpoint, ERPEndpoint(path: "/api/enrollments", responseKey: "enrollments"))
        XCTAssertEqual(ERPSection.search.endpoint, ERPEndpoint(path: "/api/suggest?kind=all&limit=20", responseKey: "results"))
        XCTAssertEqual(ERPSection.auditLog.endpoint?.path, "/api/records?table=audit_log&limit=200")
        XCTAssertNil(ERPSection.settings.endpoint)
        XCTAssertNil(ERPSection.scanner.endpoint)
        XCTAssertNil(ERPSection.outbox.endpoint)
    }

    func testMetadataFieldsStayInsideServerRecordAllowlists() {
        let allowlists: [String: Set<String>] = [
            "instructors": ["id", "name", "license_no", "phone", "salary", "email", "status"],
            "vehicles": ["id", "reg_no", "type", "model", "insurance_date", "fitness_date", "status", "notes", "issued_by"],
            "billing": ["id", "invoice_no", "student_id", "total", "paid", "due", "method", "date", "status", "notes", "issued_by", "custom_bill_no"],
            "expenses": ["id", "category", "amount", "date", "description", "vendor", "method", "status", "issued_by"],
            "incomes": ["id", "category", "amount", "date", "description", "source", "method", "status", "issued_by"],
            "attendance": ["id", "student_id", "course_id", "date", "status", "check_in", "check_out", "notes", "issued_by"],
            "scheduling": ["id", "student_id", "instructor_id", "vehicle_id", "date", "time", "type", "status", "notes", "issued_by"],
            "license_tests": ["id", "student_id", "test_type", "date", "result", "score", "notes", "issued_by"],
            "certificates": ["id", "student_id", "type", "issue_date", "cert_no"],
            "inventory": ["id", "item", "category", "quantity", "unit_price", "supplier", "min_stock", "issued_by"],
            "employees": ["id", "name", "role", "phone", "salary", "join_date", "status"],
            "notifications": ["id", "message", "type", "date", "read"],
            "users": ["id", "username", "full_name", "role", "phone", "email", "active", "last_login", "created_at"],
            "audit_log": ["id", "user", "action", "timestamp", "details"],
            "services": ["id", "name", "type", "duration_days", "price_per_day", "total_price", "description", "active", "created_at", "issued_by"],
            "inquiries": ["id", "name", "phone", "email", "address", "interested_course", "source", "status", "follow_up_date", "notes", "created_at", "updated_at", "issued_by"],
            "assets": ["id", "asset_no", "name", "category", "purchase_date", "cost", "status", "notes", "created_at", "issued_by"],
            "staff_attendance": ["id", "user_id", "staff_name", "date", "status", "check_in", "check_out", "notes", "created_by", "created_at", "issued_by"]
        ]
        for metadata in BuiltInMetadata.all {
            XCTAssertEqual(metadata.fields.last?.key, "issued_by", metadata.id)
            XCTAssertTrue(metadata.fields.last?.readOnly == true, metadata.id)
            XCTAssertFalse(metadata.fields.contains { ["id", "created_at", "updated_at", "created_by"].contains($0.key) }, metadata.id)
            XCTAssertTrue(metadata.createFieldKeys.isSubset(of: Set(metadata.fields.map(\.key))), metadata.id)
            XCTAssertTrue(metadata.updateFieldKeys.isSubset(of: Set(metadata.fields.map(\.key))), metadata.id)
            if let table = metadata.table {
                // Users use the named StaffCreate/Update DTO, not the generic record DTO.
                let allowed = table == "users"
                    ? allowlists[table]!.union(["password", "permissions", "blur_dashboard"])
                    : (allowlists[table] ?? [])
                let native = Set(metadata.fields.map(\.key)).subtracting(["issued_by"])
                XCTAssertTrue(native.isSubset(of: allowed), "\(metadata.id): \(native.subtracting(allowed))")
            }
        }
    }

    func testCreateAndUpdateFieldAllowlistsFollowNamedRoutes() {
        XCTAssertFalse(BuiltInMetadata.auditLog.supportsCreate)
        XCTAssertFalse(BuiltInMetadata.auditLog.supportsUpdate)
        XCTAssertTrue(BuiltInMetadata.notifications.supportsCreate)
        XCTAssertTrue(BuiltInMetadata.notifications.supportsUpdate)
        XCTAssertTrue(BuiltInMetadata.enrollments.createFieldKeys.contains("student_id"))
        XCTAssertTrue(BuiltInMetadata.enrollments.createFieldKeys.contains("course_id"))
        XCTAssertFalse(BuiltInMetadata.enrollments.updateFieldKeys.contains("student_id"))
        XCTAssertFalse(BuiltInMetadata.enrollments.updateFieldKeys.contains("course_id"))
        for metadata in [BuiltInMetadata.expenses, .incomes, .instructors, .employees] {
            XCTAssertFalse(metadata.createFieldKeys.contains("status"), metadata.id)
            XCTAssertTrue(metadata.updateFieldKeys.contains("status"), metadata.id)
        }
        XCTAssertEqual(BuiltInMetadata.expenses.createPath, "/api/expenses")
        XCTAssertEqual(BuiltInMetadata.expenses.updatePath(id: 7), "/api/records/expenses/7")
        XCTAssertEqual(BuiltInMetadata.inventory.createPath, "/api/inventory")
        XCTAssertEqual(BuiltInMetadata.enrollments.updatePath(id: 9), "/api/enrollments/9")
        XCTAssertEqual(BuiltInMetadata.schedules.createPath, "/api/scheduling")
    }

    func testEverySectionMetadataMappingAndLabelIsLocalized() {
        for section in ERPSection.allCases {
            for language in AppLanguage.allCases {
                XCTAssertTrue(L10n.hasTranslation(section.titleKey, language: language), "\(section.rawValue): \(section.titleKey)")
            }
        }
        for metadata in BuiltInMetadata.all {
            XCTAssertEqual(BuiltInMetadata.forSection(ERPSection.allCases.first { BuiltInMetadata.forSection($0)?.id == metadata.id }!)?.id, metadata.id)
            for language in AppLanguage.allCases {
                XCTAssertTrue(L10n.hasTranslation(metadata.titleKey, language: language), metadata.titleKey)
                for field in metadata.fields {
                    XCTAssertTrue(L10n.hasTranslation(field.labelKey, language: language), field.labelKey)
                }
            }
        }
        for key in BuiltInMetadata.permissionKeys {
            for language in AppLanguage.allCases {
                XCTAssertTrue(L10n.hasTranslation("permission.\(key)", language: language), key)
            }
        }
        XCTAssertNil(BuiltInMetadata.forSection(.payments))
        XCTAssertNil(BuiltInMetadata.forSection(.statement))
        XCTAssertEqual(BuiltInMetadata.forSection(.staffAttendance)?.id, "staff_attendance")
        XCTAssertEqual(BuiltInMetadata.forSection(.licenseTests)?.id, "license_tests")
    }

    func testOpenAPIMergePreservesMoneyAndMutationAllowlists() {
        let document = """
        {"components":{"schemas":{"ExpenseCreateRequest":{"required":["amount"],
        "properties":{"amount":{"type":"number"},"unsafe":{"type":"string"}}}}}}
        """
        let merged = OpenAPIMetadataParser.merge(Data(document.utf8), metadata: BuiltInMetadata.expenses)
        XCTAssertTrue(merged.fields.first { $0.key == "amount" }?.money == true)
        XCTAssertFalse(merged.fields.contains { $0.key == "unsafe" })
        XCTAssertEqual(merged.createFieldKeys, BuiltInMetadata.expenses.createFieldKeys)
        XCTAssertEqual(merged.updateFieldKeys, BuiltInMetadata.expenses.updateFieldKeys)
    }

    func testNumericValidationRejectsNonFiniteNegativeAndInvalidReferences() {
        let fields = BuiltInMetadata.expenses.fields + BuiltInMetadata.attendance.fields + BuiltInMetadata.inventory.fields
        let invalid = FormPayload.invalidNumericFields(fields: fields, values: [
            "amount": .string("NaN"), "student_id": .string("0"), "quantity": .string("-1")
        ])
        XCTAssertEqual(Set(invalid), Set(["amount", "student_id", "quantity"]))
        let payload = FormPayload.payload(fields: BuiltInMetadata.expenses.fields, values: ["amount": .string("NaN")])
        XCTAssertNil(payload["amount"])
    }

    func testCourseReferencesHonorSelectableAndRetainOnlySelectedHistory() {
        let selectable: [String: JSONValue] = [
            "id": .number(1), "name": .string("Car - 7 days"), "type": .string("Car"),
            "duration_days": .number(7), "active": .bool(true), "deleted": .bool(false),
            "selectable": .bool(true)
        ]
        let retired: [String: JSONValue] = [
            "id": .number(2), "name": .string("Custom Course"), "type": .string("Custom"),
            "active": .bool(true), "deleted": .bool(false), "selectable": .bool(false)
        ]
        let deleted: [String: JSONValue] = [
            "id": .number(3), "name": .string("Bike - 1 days"), "type": .string("Bike"),
            "active": .bool(false), "deleted": .bool(true), "selectable": .bool(false)
        ]
        let records = [selectable, retired, deleted]
        XCTAssertTrue(CoursePackagePolicy.isSelectable(selectable))
        XCTAssertFalse(CoursePackagePolicy.isSelectable(retired))
        XCTAssertFalse(CoursePackagePolicy.isSelectable(deleted))
        XCTAssertEqual(CoursePackagePolicy.selectableRecords(records).map { $0.int("id") }, [1])
        XCTAssertEqual(CoursePackagePolicy.referenceRecords(records, selectedID: 3).map { $0.int("id") }, [1, 3])
        XCTAssertEqual(CoursePackagePolicy.referenceRecords(records, selectedID: 0).map { $0.int("id") }, [1])
    }

    func testCourseCreateUsesExactSelectableCatalogueIdentity() throws {
        let selected: [String: JSONValue] = [
            "id": .number(7), "name": .string("Car - 7 days"), "type": .string("Car"),
            "duration_days": .number(7), "fee": .number(5000), "active": .bool(true),
            "deleted": .bool(false), "selectable": .bool(true)
        ]
        let payload = try XCTUnwrap(CoursePackagePolicy.createPayload(selected: selected, values: [
            "name": .string("Arbitrary custom package"), "type": .string("Custom"),
            "duration_days": .string("3650"), "fee": .string("5100"),
            "description": .string("Negotiated fee"), "active": .bool(true)
        ]))
        XCTAssertEqual(payload["name"], .string("Car - 7 days"))
        XCTAssertEqual(payload["type"], .string("Car"))
        XCTAssertEqual(payload["duration_days"], .number(7))
        XCTAssertEqual(payload["fee"], .number(5100))
        var deleted = selected
        deleted["selectable"] = .bool(false)
        deleted["deleted"] = .bool(true)
        XCTAssertNil(CoursePackagePolicy.createPayload(selected: deleted, values: [:]))
    }

    func testCourseUpdatePreservesIdentityAndKeepsFreeWholeDayDuration() throws {
        let record: [String: JSONValue] = [
            "id": .number(7), "name": .string("Car - 7 days"), "type": .string("Car"),
            "duration_days": .number(7), "deleted": .bool(false)
        ]
        let payload = try XCTUnwrap(CoursePackagePolicy.updatePayload(record: record, values: [
            "name": .string("Custom"), "type": .string("Custom"),
            "duration_days": .string("45"), "fee": .string("5100"), "active": .bool(false)
        ]))
        XCTAssertNil(payload["name"])
        XCTAssertNil(payload["type"])
        XCTAssertEqual(payload["duration_days"], .number(45))
        XCTAssertEqual(payload["fee"], .number(5100))
        let fields = [FormField(key: "duration_days", kind: .integer, required: true)]
        XCTAssertTrue(FormPayload.invalidNumericFields(fields: fields, values: ["duration_days": .string("1")]).isEmpty)
        XCTAssertTrue(FormPayload.invalidNumericFields(fields: fields, values: ["duration_days": .string("3650")]).isEmpty)
        for value in ["0", "3651", "1.5", "NaN"] {
            XCTAssertEqual(FormPayload.invalidNumericFields(fields: fields, values: ["duration_days": .string(value)]), ["duration_days"], value)
        }
    }

    func testNativeExportOmitsNotesAndDescriptionAndKeepsIssuedByLast() {
        let metadata = EntityMetadata(id: "export_test", titleKey: "export.record", schemaName: "dict",
                                      createPath: "/api/records/export_test", fields: [
            FormField(key: "name", required: true), FormField(key: "amount", kind: .number, money: true),
            FormField(key: "notes", kind: .multiline), FormField(key: "description", kind: .multiline)
        ])
        let text = NativeExport.recordText(title: "Receipt", metadata: metadata, record: [
            "name": .string("Test"), "amount": .number(1250), "notes": .string("SECRET NOTES"),
            "description": .string("SECRET DESCRIPTION"), "issued_by": .string("Administrator")
        ])
        XCTAssertTrue(text.contains("Test"))
        XCTAssertTrue(text.contains("1250"))
        XCTAssertFalse(text.contains("SECRET"))
        XCTAssertFalse(text.localizedCaseInsensitiveContains("notes"))
        XCTAssertFalse(text.localizedCaseInsensitiveContains("description"))
        XCTAssertEqual(text.split(separator: "\n").last, "Issued by: Administrator")
        let summary = NativeExport.summaryText(title: "Statement", entries: [("Total", "100")], issuedBy: "Administrator")
        XCTAssertEqual(summary.split(separator: "\n").last, "Issued by: Administrator")
    }

    private func user(role: String = "Staff", permissions: [String: Bool]) -> ERPUser {
        ERPUser(id: 1, username: "tester", fullName: "Test User", role: role,
                permissions: permissions, mustChangePassword: false, blurDashboard: false)
    }
}
