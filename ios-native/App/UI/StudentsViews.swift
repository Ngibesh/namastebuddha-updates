import SwiftUI
import UIKit

struct StudentListView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit: Bool = false
    @State private var search = ""
    @State private var courseGroup = "All"

    private var language: AppLanguage { preferences.language }
    private var students: [[String: JSONValue]] {
        repository.rows(.students).compactMap { $0.objectValue }.filter { row in
            (search.isEmpty || [row.string("name"), row.string("admission_no"), row.string("phone")]
                .contains { $0.localizedCaseInsensitiveContains(search) }) &&
            (courseGroup == "All" || row.string("course_type") == courseGroup || row.string("package_name") == courseGroup)
        }
    }

    var body: some View {
        List {
            if repository.sections[ERPSection.students.rawValue]?.fromOfflineCache == true {
                OfflineBanner(visible: true)
            }
            ForEach(identifiedRecords(students)) { item in
                let student = item.record
                NavigationLink { StudentDetailView(student: student, repository: repository, replay: replay, canEdit: canEdit) } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "person.crop.circle.fill")
                            .font(.title2).foregroundStyle(NativeTheme.accent)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(student.string("name")).font(.headline)
                            Text("\(student.string("admission_no")) · \(student.string("phone"))")
                                .font(.caption).foregroundStyle(.secondary)
                            Text(student.string("package_name").isEmpty ? student.string("course_name") : student.string("package_name"))
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text(MoneyFormatter.string(NBFinancials.decimal(student["final_amount"]), language: language))
                            .font(.caption.weight(.semibold))
                    }
                    .padding(.vertical, 4)
                }
            }
            if students.isEmpty {
                NativeEmptyState(L10n.string("common.no_records", language: language), systemImage: "person.3")
            }
        }
        .listStyle(.insetGrouped)
        .searchable(text: $search, prompt: L10n.string("common.search", language: language))
        .toolbar {
            ToolbarItem(placement: .navigationBarTrailing) {
                Menu {
                    Picker(L10n.string("common.package", language: language), selection: $courseGroup) {
                        ForEach(["All", "Car", "Bike", "Scooter", "Other"], id: \.self) { Text($0).tag($0) }
                    }
                } label: { Image(systemName: "line.3.horizontal.decrease.circle") }
            }
            ToolbarItem(placement: .navigationBarTrailing) {
                if canEdit {
                    NavigationLink { AdmissionFormView(repository: repository, replay: replay) } label: {
                        Image(systemName: "person.crop.circle.badge.plus")
                    }
                }
            }
        }
        .navigationTitle(L10n.string("students.title", language: language))
        .task { await repository.load(.students) }
        .refreshable { await repository.load(.students, force: true) }
    }
}

struct StudentDetailView: View {
    @EnvironmentObject private var preferences: Preferences
    let student: [String: JSONValue]
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit: Bool = false
    @State private var financials: JSONValue?
    @State private var detail: [String: JSONValue]?

    private var language: AppLanguage { preferences.language }
    private var record: [String: JSONValue] { detail ?? student }
    private var admissionDateTime: String {
        let date = record.string("admission_date")
        let time = record.string("admission_time")
        if date.isEmpty { return time }
        if time.isEmpty { return date }
        return "\(date) \(time)"
    }

    var body: some View {
        Form {
            Section(L10n.string("common.student", language: language)) {
                LabeledContent(L10n.string("common.name", language: language), value: record.string("name"))
                LabeledContent(L10n.string("students.admission_no", language: language), value: record.string("admission_no"))
                LabeledContent(L10n.string("common.phone", language: language), value: record.string("phone"))
                LabeledContent(L10n.string("common.address", language: language), value: record.string("address"))
                LabeledContent(L10n.string("students.admission_date", language: language), value: admissionDateTime)
            }
            Section(L10n.string("students.financials", language: language)) {
                FinancialSummaryRow(key: "common.total", amount: financials?["total_fee"].map(NBFinancials.decimal) ?? NBFinancials.decimal(record["final_amount"]))
                FinancialSummaryRow(key: "common.paid", amount: financials?["total_paid"].map(NBFinancials.decimal) ?? NBFinancials.decimal(record["advance_amount"]))
                FinancialSummaryRow(key: "common.due", amount: financials?["total_due"].map(NBFinancials.decimal) ?? max(0, NBFinancials.decimal(record["final_amount"]) - NBFinancials.decimal(record["advance_amount"])), emphasized: true)
                LabeledContent(L10n.string("students.custom_bill_no", language: language), value: record.string("custom_bill_no"))
                LabeledContent(L10n.string("common.status", language: language), value: record.string("status"))
            }
            if canEdit {
                Section {
                    NavigationLink(L10n.string("common.edit", language: language)) {
                        AdmissionFormView(repository: repository, replay: replay, student: record)
                    }
                }
            }
        }
        .navigationTitle(record.string("name"))
        .task {
            detail = await repository.loadStudent(id: student.int("id"))
            financials = await repository.loadStudentFinancials(id: student.int("id"))
        }
    }
}

struct AdmissionDraft {
    var name = ""
    var admissionNo = ""
    var phone = ""
    var address = ""
    var admissionDate = NBDate.string(Date())
    var admissionTime = "09:00"
    var packageName = ""
    private var originalPackageName = ""
    var courseID = 0
    var admissionAmount = ""
    var discountAmount = ""
    var advanceAmount = ""
    var additionalAmount = ""
    var method = "Cash"
    var customBillNo = ""
    var issuedBy = ""

    static let fieldOrder = [
        "admission_no", "custom_bill_no", "name", "phone", "address", "admission_date", "admission_time",
        "course_id", "package_name", "admission_amount", "discount_amount", "final_amount", "advance_amount",
        "additional_amount", "method"
    ]

    init(student: [String: JSONValue]? = nil, courses: [JSONValue] = [], issuedBy: String = "") {
        self.issuedBy = issuedBy
        guard let student else { return }
        name = student.string("name")
        admissionNo = student.string("admission_no")
        phone = student.string("phone")
        address = student.string("address")
        admissionDate = student.string("admission_date").isEmpty ? NBDate.string(Date()) : student.string("admission_date")
        admissionTime = student.string("admission_time").isEmpty ? "09:00" : student.string("admission_time")
        packageName = student.string("package_name")
        originalPackageName = packageName
        admissionAmount = student["admission_amount"]?.stringValue ?? ""
        discountAmount = student["discount_amount"]?.stringValue ?? ""
        advanceAmount = student["advance_amount"]?.stringValue ?? ""
        additionalAmount = student["additional"]?.stringValue ?? student["additional_amount"]?.stringValue ?? ""
        method = student.string("method").isEmpty ? "Cash" : student.string("method")
        customBillNo = student.string("custom_bill_no")
        courseID = max(0, student.int("course_id"))
        if courseID == 0 {
            let historicalNames = [student.string("course_name"), student.string("package_name")]
            if let match = courses.first(where: { historicalNames.contains($0.string("name")) }) {
                courseID = match.int("id")
            }
        }
        self.issuedBy = student.string("issued_by").isEmpty ? issuedBy : student.string("issued_by")
    }

    var figures: InvoiceFigures {
        NBFinancials.invoice(amount: NBFinancials.decimal(admissionAmount),
                             additional: NBFinancials.decimal(additionalAmount),
                             discount: NBFinancials.decimal(discountAmount),
                             advance: NBFinancials.decimal(advanceAmount),
                             paid: NBFinancials.decimal(advanceAmount))
    }

    func payload(editing: Bool, selectableCourseIDs: Set<Int>) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "name": .string(name.trimmingCharacters(in: .whitespaces)),
            "admission_no": .string(admissionNo.trimmingCharacters(in: .whitespaces)),
            "phone": .string(phone),
            "address": .string(address),
            "admission_date": .string(admissionDate),
            "admission_time": .string(admissionTime),
            "admission_amount": NBFinancials.jsonNumber(figures.amount),
            "discount_amount": NBFinancials.jsonNumber(figures.discount),
            "final_amount": NBFinancials.jsonNumber(figures.final),
            "advance_amount": NBFinancials.jsonNumber(figures.paid),
            "additional_amount": NBFinancials.jsonNumber(figures.additional),
            "method": .string(method),
            "custom_bill_no": .string(customBillNo)
        ]
        if courseID > 0 && selectableCourseIDs.contains(courseID) { body["course_id"] = .number(Double(courseID)) }
        if !editing || courseID > 0 || packageName != originalPackageName {
            body["package_name"] = .string(packageName)
        }
        return body
    }
}

struct AdmissionFormView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var student: [String: JSONValue]? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var draft: AdmissionDraft
    @State private var validation = ""
    @State private var saving = false

    private var language: AppLanguage { preferences.language }
    private var courses: [[String: JSONValue]] { repository.rows(.courses).compactMap { $0.objectValue } }
    private var courseOptions: [[String: JSONValue]] { CoursePackagePolicy.referenceRecords(courses, selectedID: draft.courseID) }
    private var selectableCourseIDs: Set<Int> { Set(CoursePackagePolicy.selectableRecords(courses).map { $0.int("id") }) }
    private var editing: Bool { student != nil }

    init(repository: ERPRepository, replay: ReplayController, student: [String: JSONValue]? = nil) {
        self.repository = repository
        self.replay = replay
        self.student = student
        _draft = State(initialValue: AdmissionDraft(student: student, courses: repository.rows(.courses),
                                                    issuedBy: replay.issuedByForCurrentSession))
    }

    var body: some View {
        Form {
            Section(L10n.string("common.student", language: language)) {
                NativeTextField(title: L10n.string("students.admission_no", language: language), text: $draft.admissionNo, capitalization: .never)
                NativeTextField(title: L10n.string("common.name", language: language), text: $draft.name, required: true)
                NativeTextField(title: L10n.string("common.phone", language: language), text: $draft.phone, keyboard: .phonePad, capitalization: .never)
                NativeTextField(title: L10n.string("common.address", language: language), text: $draft.address)
                NativeDateField(title: L10n.string("students.admission_date", language: language), text: $draft.admissionDate)
                NativeTimeField(title: L10n.string("common.time", language: language), text: $draft.admissionTime)
            }
            Section(L10n.string("common.package", language: language)) {
                Picker(L10n.string("common.package", language: language), selection: $draft.courseID) {
                    Text(L10n.string("common.none", language: language)).tag(0)
                    ForEach(identifiedRecords(courseOptions)) { item in
                        let course = item.record
                        let selected = course.int("id") == draft.courseID
                        let historicalLabel = course.bool("deleted") || !CoursePackagePolicy.isSelectable(course)
                        let packageLabel = historicalLabel && selected && !course.bool("deleted")
                            ? "\(course.string("name")) (\(L10n.string("common.status", language: language)))"
                            : course.string("name")
                        Text("\(packageLabel) · \(MoneyFormatter.string(NBFinancials.decimal(course["fee"]), language: language))")
                            .tag(course.int("id"))
                            .disabled(!CoursePackagePolicy.isSelectable(course))
                    }
                    if draft.courseID > 0 && !courses.contains(where: { $0.int("id") == draft.courseID }) {
                        Text(draft.packageName.isEmpty ? "ID #\(draft.courseID)" : draft.packageName)
                            .tag(draft.courseID)
                            .disabled(true)
                    }
                }
                .onChange(of: draft.courseID) { selected in
                    if selected == 0 {
                        draft.packageName = ""
                        draft.admissionAmount = "0"
                        return
                    }
                    if let course = courses.first(where: { $0.int("id") == selected && CoursePackagePolicy.isSelectable($0) }) {
                        draft.packageName = course.string("name")
                        draft.admissionAmount = course["fee"]?.stringValue ?? "0"
                    }
                }
            }
            Section(L10n.string("students.financials", language: language)) {
                BillingFormFields(
                    invoiceAmount: $draft.admissionAmount,
                    paidNow: $draft.advanceAmount,
                    discount: $draft.discountAmount,
                    additional: $draft.additionalAmount,
                    method: $draft.method,
                    customBillNo: $draft.customBillNo,
                    figures: draft.figures,
                    issuedBy: draft.issuedBy,
                    labels: BillingFormFieldLabels(
                        invoiceAmount: L10n.string("payments.invoice_amount", language: language),
                        paidNow: L10n.string("payments.paid_now", language: language),
                        discount: L10n.string("field.discount_amount", language: language),
                        additional: L10n.string("billing.additional", language: language),
                        method: L10n.string("common.method", language: language),
                        customBillNo: L10n.string("students.custom_bill_no", language: language),
                        issuedBy: L10n.string("common.issued_by", language: language)
                    )
                )
            }
            FormMessage(message: validation)
            Section {
                Button {
                    Task { await save() }
                } label: {
                    HStack {
                        if saving { ProgressView() }
                        LocalizedText(editing ? "common.save" : "students.admission")
                    }
                    .frame(maxWidth: .infinity)
                }
                .disabled(saving)
            }
        }
        .navigationTitle(L10n.string(editing ? "common.edit" : "students.admission", language: language))
        .task { await repository.loadDependencies([.courses]) }
    }

    private func save() async {
        let digits = draft.phone.filter(\.isNumber)
        guard !draft.name.trimmingCharacters(in: .whitespaces).isEmpty else { validation = L10n.string("validation.name", language: language); return }
        guard digits.isEmpty || digits.count == 10 else { validation = L10n.string("validation.phone", language: language); return }
        guard editing || selectableCourseIDs.contains(draft.courseID) else { validation = L10n.string("validation.package", language: language); return }
        saving = true
        defer { saving = false }
        do {
            let descriptor = try MutationDescriptor(kind: .admission,
                                                    title: editing ? L10n.string("common.edit", language: language) : L10n.string("students.admission", language: language),
                                                    method: editing ? "PATCH" : "POST",
                                                    path: editing ? "/api/students/\(student?["id"]?.intValue ?? 0)" : "/api/students",
                                                    body: draft.payload(editing: editing, selectableCourseIDs: selectableCourseIDs))
            _ = try await replay.enqueue(descriptor)
            dismiss()
        } catch { validation = error.localizedDescription }
    }
}
