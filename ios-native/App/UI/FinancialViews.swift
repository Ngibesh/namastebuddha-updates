import SwiftUI

/// Labels are supplied by each form so localized wording stays at the call site,
/// while the visible order, totals and Issued-by-last rule live in one place.
struct BillingFormFieldLabels {
    let invoiceAmount: String
    let paidNow: String
    let discount: String
    let additional: String
    let method: String
    let customBillNo: String
    let issuedBy: String
}

/// Shared billing mechanism used by Income, Pay and Admission forms. No notes or
/// description is rendered here; Issued by is always the last field.
struct BillingFormFields: View {
    @Binding var invoiceAmount: String
    @Binding var paidNow: String
    @Binding var discount: String
    @Binding var additional: String
    @Binding var method: String
    @Binding var customBillNo: String
    let figures: InvoiceFigures
    let issuedBy: String
    let labels: BillingFormFieldLabels
    var methodOptions: [String] = ["Cash", "Bank Transfer", "Digital Payment", "Cheque", "Other"]

    var body: some View {
        DecimalField(title: labels.invoiceAmount, text: $invoiceAmount)
        DecimalField(title: labels.paidNow, text: $paidNow)
        DecimalField(title: labels.discount, text: $discount)
        DecimalField(title: labels.additional, text: $additional)
        FinancialSummaryRow(key: "common.total", amount: figures.final)
        FinancialSummaryRow(key: "common.final", amount: figures.final, emphasized: true)
        FinancialSummaryRow(key: "common.paid", amount: figures.paid)
        FinancialSummaryRow(key: "common.advance", amount: figures.paid, emphasized: true)
        FinancialSummaryRow(key: "common.due", amount: figures.due)
        FinancialSummaryRow(key: "common.balance_due", amount: figures.due, emphasized: true)
        Picker(labels.method, selection: $method) {
            ForEach(methodOptions, id: \.self) { Text($0).tag($0) }
        }
        NativeTextField(title: labels.customBillNo, text: $customBillNo, capitalization: .never)
        LabeledContent(labels.issuedBy, value: issuedBy)
    }
}

struct PaymentListView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @State private var search = ""

    private var language: AppLanguage { preferences.language }
    private var payments: [[String: JSONValue]] {
        repository.rows(.payments).compactMap(\.objectValue).filter { row in
            search.isEmpty || [row.string("student_name"), row.string("receipt_no"),
                               row.string("invoice_no"), row.string("custom_bill_no")]
                .contains { $0.localizedCaseInsensitiveContains(search) }
        }
    }

    var body: some View {
        List {
            if repository.sections[ERPSection.payments.rawValue]?.fromOfflineCache == true {
                OfflineBanner(visible: true)
            }
            ForEach(identifiedRecords(payments)) { item in
                let payment = item.record
                NavigationLink {
                    PaymentDetailView(payment: payment, repository: repository, replay: replay, canEdit: canEdit)
                } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "indianrupeisign.circle.fill")
                            .font(.title2).foregroundStyle(NativeTheme.success)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(payment.string("student_name")).font(.headline)
                            Text("\(payment.string("receipt_no")) · \(payment.string("date"))")
                                .font(.caption).foregroundStyle(.secondary)
                            Text(payment.string("method")).font(.caption2).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text(MoneyFormatter.string(NBFinancials.decimal(payment["amount"]), language: language))
                            .font(.subheadline.weight(.bold))
                    }
                }
            }
            if payments.isEmpty {
                NativeEmptyState(L10n.string("common.no_records", language: language), systemImage: "indianrupeisign.circle")
            }
        }
        .listStyle(.insetGrouped)
        .searchable(text: $search, prompt: L10n.string("common.search", language: language))
        .navigationTitle(L10n.string("payments.title", language: language))
        .toolbar {
            if canEdit {
                ToolbarItem(placement: .navigationBarTrailing) {
                    NavigationLink { PaymentFormView(repository: repository, replay: replay) } label: {
                        Image(systemName: "plus.circle.fill")
                    }
                }
            }
        }
        .task {
            await repository.load(.students)
            await repository.load(.courses)
            await repository.load(.payments)
        }
        .refreshable { await repository.load(.payments, force: true) }
    }
}

struct PaymentDetailView: View {
    @EnvironmentObject private var preferences: Preferences
    let payment: [String: JSONValue]
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @State private var receiptURL: IdentifiedURL?
    @State private var message = ""

    private var language: AppLanguage { preferences.language }

    var body: some View {
        Form {
            Section(L10n.string("common.student", language: language)) {
                LabeledContent(L10n.string("common.name", language: language), value: payment.string("student_name"))
                LabeledContent(L10n.string("students.admission_no", language: language), value: payment.string("admission_no"))
                LabeledContent(L10n.string("payments.receipt_no", language: language), value: payment.string("receipt_no"))
                LabeledContent(L10n.string("payments.invoice_no", language: language), value: payment.string("invoice_no"))
                LabeledContent(L10n.string("students.custom_bill_no", language: language), value: payment.string("custom_bill_no"))
            }
            Section(L10n.string("students.financials", language: language)) {
                LabeledContent(L10n.string("common.amount", language: language),
                               value: MoneyFormatter.string(NBFinancials.decimal(payment["amount"]), language: language))
                FinancialSummaryRow(key: "payments.balance_before", amount: NBFinancials.decimal(payment["balance_before"]))
                FinancialSummaryRow(key: "common.due", amount: NBFinancials.decimal(payment["balance_after"]), emphasized: true)
                if NBFinancials.decimal(payment["credit_after"]) > 0 {
                    FinancialSummaryRow(key: "common.credit", amount: NBFinancials.decimal(payment["credit_after"]))
                }
                LabeledContent(L10n.string("common.method", language: language), value: payment.string("method"))
                LabeledContent(L10n.string("common.date", language: language), value: payment.string("date"))
                LabeledContent(L10n.string("common.status", language: language), value: payment.string("status"))
            }
            if canEdit {
                Section {
                    NavigationLink(L10n.string("common.edit", language: language)) {
                        PaymentFormView(repository: repository, replay: replay, payment: payment)
                    }
                }
            }
            Section {
                Button {
                    Task {
                        message = ""
                        if let url = await repository.loadReceiptLink(paymentID: payment.int("id")) {
                            receiptURL = IdentifiedURL(url: url)
                        } else {
                            message = L10n.string("error.offline", language: language)
                        }
                    }
                } label: { Label(L10n.string("payments.receipt", language: language), systemImage: "doc.text") }
                FormMessage(message: message)
            }
            Section {
                LabeledContent(L10n.string("common.issued_by", language: language), value: payment.string("issued_by"))
            }
        }
        .navigationTitle(payment.string("receipt_no"))
        .sheet(item: $receiptURL) { item in ReceiptDetailView(url: item.url, repository: repository) }
    }
}

struct PaymentDraft {
    var studentID = 0
    var courseID = 0
    var invoiceAmount = ""
    var amount = ""
    var additional = ""
    var discount = ""
    var method = "Cash"
    var invoiceNo = ""
    var customBillNo = ""
    var date = NBDate.string(Date())
    var notes = ""
    var issuedBy = ""

    init(payment: [String: JSONValue]? = nil, issuedBy: String = "") {
        self.issuedBy = issuedBy
        guard let payment else { return }
        studentID = payment.int("student_id")
        courseID = payment.int("course_id")
        let recordedAmount: String
        if let text = payment["amount"]?.stringValue {
            recordedAmount = text
        } else if let number = payment["amount"]?.doubleValue {
            recordedAmount = String(number)
        } else {
            recordedAmount = ""
        }
        invoiceAmount = recordedAmount
        amount = recordedAmount
        method = payment.string("method")
        invoiceNo = payment.string("invoice_no")
        customBillNo = payment.string("custom_bill_no")
        date = payment.string("date").isEmpty ? NBDate.string(Date()) : payment.string("date")
        // Notes stay in the API payload when editing but are no longer shown in the UI.
        notes = payment.string("notes")
        self.issuedBy = payment.string("issued_by").isEmpty ? issuedBy : payment.string("issued_by")
    }

    var figures: InvoiceFigures {
        NBFinancials.invoice(amount: NBFinancials.decimal(invoiceAmount),
                             additional: NBFinancials.decimal(additional),
                             discount: NBFinancials.decimal(discount),
                             advance: NBFinancials.decimal(amount),
                             paid: NBFinancials.decimal(amount))
    }

    func payload(editing: Bool) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "amount": NBFinancials.jsonNumber(NBFinancials.decimal(amount)),
            "method": .string(method), "custom_bill_no": .string(customBillNo),
            "date": .string(date), "notes": .string(notes)
        ]
        if !editing {
            body["student_id"] = .number(Double(studentID))
            body["invoice_no"] = .string(invoiceNo)
            if courseID > 0 { body["course_id"] = .number(Double(courseID)) }
        }
        return body
    }
}

struct PaymentFormView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var payment: [String: JSONValue]? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var draft: PaymentDraft
    @State private var validation = ""
    @State private var saving = false

    private var language: AppLanguage { preferences.language }
    private var editing: Bool { payment != nil }
    private var students: [[String: JSONValue]] { repository.rows(.students).compactMap(\.objectValue) }
    private var courses: [[String: JSONValue]] { repository.rows(.courses).compactMap(\.objectValue) }
    private var courseOptions: [[String: JSONValue]] { CoursePackagePolicy.referenceRecords(courses, selectedID: draft.courseID) }
    private var selectableCourseIDs: Set<Int> { Set(CoursePackagePolicy.selectableRecords(courses).map { $0.int("id") }) }

    init(repository: ERPRepository, replay: ReplayController, payment: [String: JSONValue]? = nil) {
        self.repository = repository
        self.replay = replay
        self.payment = payment
        _draft = State(initialValue: PaymentDraft(payment: payment, issuedBy: replay.issuedByForCurrentSession))
    }

    var body: some View {
        Form {
            Section(L10n.string("common.student", language: language)) {
                Picker(L10n.string("common.student", language: language), selection: $draft.studentID) {
                    Text(L10n.string("common.none", language: language)).tag(0)
                    ForEach(identifiedRecords(students)) { item in
                        let student = item.record
                        Text("\(student.string("name")) · \(student.string("admission_no"))").tag(student.int("id"))
                    }
                }
                .disabled(editing)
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
                        let courseName = payment?.string("course_name") ?? ""
                        let historicalName = courseName.isEmpty ? (payment?.string("package_name") ?? "") : courseName
                        Text(historicalName.isEmpty ? "ID #\(draft.courseID)" : historicalName)
                            .tag(draft.courseID)
                            .disabled(true)
                    }
                }
                .disabled(editing)
                .onChange(of: draft.courseID) { id in
                    guard !editing, id > 0 else { return }
                    guard let course = courses.first(where: { $0.int("id") == id && CoursePackagePolicy.isSelectable($0) }) else { return }
                    if NBFinancials.decimal(draft.invoiceAmount) == 0 {
                        draft.invoiceAmount = course["fee"]?.stringValue ?? "0"
                    }
                }
            }
            Section(L10n.string("students.financials", language: language)) {
                BillingFormFields(
                    invoiceAmount: $draft.invoiceAmount,
                    paidNow: $draft.amount,
                    discount: $draft.discount,
                    additional: $draft.additional,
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
                        LocalizedText(editing ? "common.save" : "payments.new").frame(maxWidth: .infinity)
                    }
                }.disabled(saving)
            }
        }
        .navigationTitle(L10n.string(editing ? "common.edit" : "payments.new", language: language))
        .task { await repository.loadDependencies([.students, .courses]) }
    }

    private func save() async {
        guard editing || draft.studentID > 0 else { validation = L10n.string("validation.student", language: language); return }
        guard editing || draft.courseID <= 0 || selectableCourseIDs.contains(draft.courseID) else { validation = L10n.string("validation.package", language: language); return }
        guard draft.figures.final > 0 else { validation = L10n.string("validation.amount", language: language); return }
        guard NBFinancials.decimal(draft.amount) > 0 else { validation = L10n.string("validation.amount", language: language); return }
        saving = true
        defer { saving = false }
        do {
            let descriptor = try MutationDescriptor(kind: .payment,
                                                    title: L10n.string(editing ? "common.edit" : "payments.new", language: language),
                                                    method: editing ? "PATCH" : "POST",
                                                    path: editing ? "/api/payments/\(payment?["id"]?.intValue ?? 0)" : "/api/payments",
                                                    body: draft.payload(editing: editing))
            _ = try await replay.enqueue(descriptor)
            dismiss()
        } catch { validation = error.localizedDescription }
    }
}

struct InvoiceListView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @State private var search = ""

    private var language: AppLanguage { preferences.language }
    private var invoices: [[String: JSONValue]] {
        repository.rows(.billing).compactMap(\.objectValue).filter { row in
            search.isEmpty || [row.string("student_name"), row.string("invoice_no"), row.string("custom_bill_no"),
                               row.string("package_name"), row.string("issued_by")]
                .contains { $0.localizedCaseInsensitiveContains(search) }
        }
    }

    var body: some View {
        List {
            if repository.sections[ERPSection.billing.rawValue]?.fromOfflineCache == true { OfflineBanner(visible: true) }
            ForEach(identifiedRecords(invoices)) { item in
                let invoice = item.record
                NavigationLink { InvoiceDetailView(invoice: invoice, repository: repository, replay: replay, canEdit: canEdit) } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "doc.text.fill").font(.title2).foregroundStyle(NativeTheme.accent)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(invoice.string("student_name")).font(.headline)
                            Text("\(invoice.string("invoice_no")) · \(invoice.string("date"))")
                                .font(.caption).foregroundStyle(.secondary)
                            Text(invoice.string("status")).font(.caption2).foregroundStyle(NativeTheme.warning)
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 3) {
                            Text(MoneyFormatter.string(NBFinancials.decimal(invoice["total"]), language: language))
                                .font(.subheadline.weight(.bold))
                            Text("\(L10n.string("common.due", language: language)): \(MoneyFormatter.string(NBFinancials.decimal(invoice["due"]), language: language))")
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            if invoices.isEmpty { NativeEmptyState(L10n.string("common.no_records", language: language), systemImage: "doc.text") }
        }
        .listStyle(.insetGrouped)
        .searchable(text: $search, prompt: L10n.string("common.search", language: language))
        .navigationTitle(L10n.string("billing.title", language: language))
        .toolbar {
            if canEdit {
                ToolbarItem(placement: .navigationBarTrailing) {
                    NavigationLink { InvoiceFormView(repository: repository, replay: replay) } label: {
                        Image(systemName: "plus.circle.fill")
                    }
                }
            }
        }
        .task {
            await repository.load(.students)
            await repository.load(.courses)
            await repository.load(.billing)
        }
        .refreshable { await repository.load(.billing, force: true) }
    }
}

struct InvoiceDetailView: View {
    @EnvironmentObject private var preferences: Preferences
    let invoice: [String: JSONValue]
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @State private var document: InvoiceDocument?

    private var language: AppLanguage { preferences.language }

    var body: some View {
        Form {
            Section {
                LabeledContent(L10n.string("common.name", language: language), value: invoice.string("student_name"))
                LabeledContent(L10n.string("students.admission_no", language: language), value: invoice.string("admission_no"))
                LabeledContent(L10n.string("billing.invoice_no", language: language), value: invoice.string("invoice_no"))
                LabeledContent(L10n.string("students.custom_bill_no", language: language), value: invoice.string("custom_bill_no"))
                LabeledContent(L10n.string("common.date", language: language), value: invoice.string("date"))
                LabeledContent(L10n.string("common.status", language: language), value: invoice.string("status"))
            }
            Section(L10n.string("students.financials", language: language)) {
                FinancialSummaryRow(key: "common.amount", amount: NBFinancials.decimal(invoice["amount"]))
                FinancialSummaryRow(key: "billing.additional", amount: NBFinancials.decimal(invoice["tax"]))
                FinancialSummaryRow(key: "common.discount", amount: NBFinancials.decimal(invoice["discount"]))
                FinancialSummaryRow(key: "common.final", amount: NBFinancials.decimal(invoice["total"]), emphasized: true)
                FinancialSummaryRow(key: "common.paid", amount: NBFinancials.decimal(invoice["paid"]))
                FinancialSummaryRow(key: "common.due", amount: NBFinancials.decimal(invoice["due"]), emphasized: true)
                LabeledContent(L10n.string("common.method", language: language), value: invoice.string("method"))
                LabeledContent(L10n.string("common.package", language: language), value: invoice.string("package_name"))
            }
            if canEdit {
                Section {
                    NavigationLink(L10n.string("common.edit", language: language)) {
                        InvoiceFormView(repository: repository, replay: replay, invoice: invoice)
                    }
                }
            }
            Section {
                Button {
                    Task {
                        if let url = await repository.loadInvoiceLink(billingID: invoice.int("id")) {
                            document = InvoiceDocument(url: url)
                        }
                    }
                } label: { Label(L10n.string("billing.view_pdf", language: language), systemImage: "doc.richtext") }
            }
            Section { LabeledContent(L10n.string("common.issued_by", language: language), value: invoice.string("issued_by")) }
        }
        .navigationTitle(invoice.string("invoice_no"))
        .sheet(item: $document) { InvoicePDFView(document: $0, repository: repository) }
    }
}

struct InvoiceDraft {
    var studentID = 0
    var courseID = 0
    var packageName = ""
    var amount = ""
    var additional = ""
    var discount = ""
    var advance = ""
    var paid = ""
    var method = "Cash"
    var customBillNo = ""
    var date = NBDate.string(Date())
    var notes = ""
    var status = "Issued"
    var issuedBy = ""

    init(invoice: [String: JSONValue]? = nil, courses: [JSONValue] = [], issuedBy: String = "") {
        self.issuedBy = issuedBy
        guard let invoice else { return }
        studentID = invoice.int("student_id")
        packageName = invoice.string("package_name")
        courseID = max(0, invoice.int("course_id"))
        if courseID == 0, let course = courses.first(where: { $0["name"]?.stringValue == packageName }) { courseID = course.int("id") }
        amount = invoice["amount"]?.stringValue ?? ""
        additional = invoice["tax"]?.stringValue ?? ""
        discount = invoice["discount"]?.stringValue ?? ""
        advance = invoice["advance_amount"]?.stringValue ?? ""
        paid = invoice["paid"]?.stringValue ?? ""
        method = invoice.string("method")
        customBillNo = invoice.string("custom_bill_no")
        date = invoice.string("date")
        notes = invoice.string("notes")
        status = invoice.string("status")
        self.issuedBy = invoice.string("issued_by").isEmpty ? issuedBy : invoice.string("issued_by")
    }

    var figures: InvoiceFigures {
        NBFinancials.invoice(amount: NBFinancials.decimal(amount), additional: NBFinancials.decimal(additional),
                             discount: NBFinancials.decimal(discount), advance: NBFinancials.decimal(advance),
                             paid: NBFinancials.decimal(paid))
    }

    func payload(editing: Bool) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "amount": NBFinancials.jsonNumber(NBFinancials.decimal(amount)),
            "additional": NBFinancials.jsonNumber(NBFinancials.decimal(additional)),
            "discount": NBFinancials.jsonNumber(NBFinancials.decimal(discount)),
            "method": .string(method), "custom_bill_no": .string(customBillNo),
            "date": .string(date), "notes": .string(notes)
        ]
        if editing {
            body["status"] = .string(status)
        } else {
            body["student_id"] = .number(Double(studentID))
            body["package_name"] = .string(packageName)
            if courseID > 0 { body["course_id"] = .number(Double(courseID)) }
            body["advance_amount"] = NBFinancials.jsonNumber(figures.paid)
            body["paid"] = NBFinancials.jsonNumber(figures.paid)
        }
        return body
    }
}

struct InvoiceFormView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var invoice: [String: JSONValue]? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var draft: InvoiceDraft
    @State private var validation = ""
    @State private var saving = false

    private var language: AppLanguage { preferences.language }
    private var editing: Bool { invoice != nil }
    private var students: [[String: JSONValue]] { repository.rows(.students).compactMap(\.objectValue) }
    private var courses: [[String: JSONValue]] { repository.rows(.courses).compactMap(\.objectValue) }
    private var courseOptions: [[String: JSONValue]] { CoursePackagePolicy.referenceRecords(courses, selectedID: draft.courseID) }
    private var selectableCourseIDs: Set<Int> { Set(CoursePackagePolicy.selectableRecords(courses).map { $0.int("id") }) }

    init(repository: ERPRepository, replay: ReplayController, invoice: [String: JSONValue]? = nil) {
        self.repository = repository
        self.replay = replay
        self.invoice = invoice
        _draft = State(initialValue: InvoiceDraft(invoice: invoice, courses: repository.rows(.courses),
                                                  issuedBy: replay.issuedByForCurrentSession))
    }

    var body: some View {
        Form {
            Section(L10n.string("common.student", language: language)) {
                Picker(L10n.string("common.student", language: language), selection: $draft.studentID) {
                    Text(L10n.string("common.none", language: language)).tag(0)
                    ForEach(identifiedRecords(students)) { item in
                        let student = item.record
                        Text("\(student.string("name")) · \(student.string("admission_no"))").tag(student.int("id"))
                    }
                }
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
                .onChange(of: draft.courseID) { id in
                    guard !editing else { return }
                    if id == 0 {
                        draft.packageName = ""
                        return
                    }
                    guard let course = courses.first(where: { $0.int("id") == id && CoursePackagePolicy.isSelectable($0) }) else { return }
                    draft.packageName = course.string("name")
                    if NBFinancials.decimal(draft.amount) == 0 { draft.amount = course["fee"]?.stringValue ?? "0" }
                }
            }
            .disabled(editing)
            Section(L10n.string("students.financials", language: language)) {
                BillingFormFields(
                    invoiceAmount: $draft.amount,
                    paidNow: $draft.paid,
                    discount: $draft.discount,
                    additional: $draft.additional,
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
                        LocalizedText(editing ? "common.save" : "billing.new").frame(maxWidth: .infinity)
                    }
                }.disabled(saving)
            }
        }
        .navigationTitle(L10n.string(editing ? "common.edit" : "billing.new", language: language))
        .task { await repository.loadDependencies([.students, .courses]) }
    }

    private func save() async {
        guard editing || draft.studentID > 0 else { validation = L10n.string("validation.student", language: language); return }
        guard editing || draft.courseID <= 0 || selectableCourseIDs.contains(draft.courseID) else { validation = L10n.string("validation.package", language: language); return }
        guard draft.figures.final > 0 else { validation = L10n.string("validation.amount", language: language); return }
        saving = true
        defer { saving = false }
        do {
            let descriptor = try MutationDescriptor(kind: .invoice,
                                                    title: L10n.string(editing ? "common.edit" : "billing.new", language: language),
                                                    method: editing ? "PATCH" : "POST",
                                                    path: editing ? "/api/billing/\(invoice?["id"]?.intValue ?? 0)" : "/api/billing",
                                                    body: draft.payload(editing: editing))
            _ = try await replay.enqueue(descriptor)
            dismiss()
        } catch { validation = error.localizedDescription }
    }
}
