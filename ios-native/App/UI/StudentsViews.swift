import PhotosUI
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
    private var instructorName: String {
        if let name = record["instructor_name"]?.stringValue, !name.isEmpty { return name }
        let id = record.int("instructor_id")
        guard id > 0 else { return L10n.string("common.none", language: language) }
        if let name = repository.instructorReferences.compactMap(\.objectValue)
            .first(where: { $0.int("id") == id })?.string("name"), !name.isEmpty {
            return name
        }
        return "ID #\(id)"
    }

    var body: some View {
        Form {
            Section(L10n.string("common.student", language: language)) {
                LabeledContent(L10n.string("common.name", language: language), value: record.string("name"))
                LabeledContent(L10n.string("students.admission_no", language: language), value: record.string("admission_no"))
                LabeledContent(L10n.string("common.phone", language: language), value: record.string("phone"))
                LabeledContent(L10n.string("common.email", language: language), value: record.string("email"))
                LabeledContent(L10n.string("students.father_name", language: language), value: record.string("father_name"))
                LabeledContent(L10n.string("students.mother_name", language: language), value: record.string("mother_name"))
                LabeledContent(L10n.string("students.guardian", language: language), value: record.string("guardian"))
                LabeledContent(L10n.string("students.emergency_contact", language: language), value: record.string("emergency_contact"))
                LabeledContent(L10n.string("students.dob", language: language), value: record.string("dob"))
                LabeledContent(L10n.string("students.blood_group", language: language), value: record.string("blood_group"))
                LabeledContent(L10n.string("students.citizenship", language: language), value: record.string("citizenship"))
                LabeledContent(L10n.string("students.license_category", language: language), value: record.string("license_category"))
                LabeledContent(L10n.string("common.address", language: language), value: record.string("address"))
                LabeledContent(L10n.string("students.temporary_address", language: language), value: record.string("temporary_address"))
            }
            Section(L10n.string("common.package", language: language)) {
                LabeledContent(L10n.string("common.package", language: language), value: record.string("package_name"))
                LabeledContent(L10n.string("students.instructor", language: language), value: instructorName)
                LabeledContent(L10n.string("students.medical_notes", language: language), value: record.string("medical_notes"))
            }
            Section(L10n.string("students.general_notes", language: language)) {
                Text(record.string("notes")).foregroundStyle(.secondary)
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
            await repository.loadInstructorReferences()
            detail = await repository.loadStudent(id: student.int("id"))
            financials = await repository.loadStudentFinancials(id: student.int("id"))
        }
    }
}

struct AdmissionDraft {
    var name = ""
    var admissionNo = ""
    var fatherName = ""
    var motherName = ""
    var phone = ""
    var email = ""
    var address = ""
    var temporaryAddress = ""
    var citizenship = ""
    var dob = ""
    var bloodGroup = ""
    var medicalNotes = ""
    var licenseCategory = ""
    var packageName = ""
    var courseID = 0
    var instructorID = 0
    var notes = ""
    var admissionAmount = ""
    var discountAmount = ""
    var advanceAmount = ""
    var guardian = ""
    var emergencyContact = ""
    var photoBase64 = ""
    var customBillNo = ""
    var admissionDate = NBDate.string(Date())
    var status = "Active"
    var issuedBy = ""
    static let notesMaxLength = 2000

    static func boundedNotes(_ text: String) -> String {
        String(text.unicodeScalars.prefix(notesMaxLength))
    }

    static let fieldOrder = [
        "name", "admission_no", "father_name", "mother_name", "phone", "email", "dob", "blood_group",
        "citizenship", "address", "temporary_address", "guardian", "emergency_contact", "license_category",
        "medical_notes", "course_id", "instructor_id", "admission_amount", "discount_amount", "final_amount", "advance_amount",
        "custom_bill_no", "admission_date", "status", "notes", "issued_by"
    ]

    init(student: [String: JSONValue]? = nil, courses: [JSONValue] = [], issuedBy: String = "") {
        self.issuedBy = issuedBy
        guard let student else { return }
        name = student.string("name")
        admissionNo = student.string("admission_no")
        fatherName = student.string("father_name")
        motherName = student.string("mother_name")
        phone = student.string("phone")
        email = student.string("email")
        address = student.string("address")
        temporaryAddress = student.string("temporary_address")
        citizenship = student.string("citizenship")
        dob = student.string("dob")
        bloodGroup = student.string("blood_group")
        medicalNotes = student.string("medical_notes")
        notes = Self.boundedNotes(student.string("notes"))
        licenseCategory = student.string("license_category")
        packageName = student.string("package_name")
        instructorID = max(0, student.int("instructor_id"))
        admissionAmount = student["admission_amount"]?.stringValue ?? ""
        discountAmount = student["discount_amount"]?.stringValue ?? ""
        advanceAmount = student["advance_amount"]?.stringValue ?? ""
        guardian = student.string("guardian")
        emergencyContact = student.string("emergency_contact")
        customBillNo = student.string("custom_bill_no")
        admissionDate = student.string("admission_date").isEmpty ? NBDate.string(Date()) : student.string("admission_date")
        status = student.string("status").isEmpty ? "Active" : student.string("status")
        courseID = max(0, student.int("course_id"))
        if courseID == 0 {
            let historicalNames = [student.string("course_name"), student.string("package_name")]
            if let match = courses.first(where: { historicalNames.contains($0.string("name")) }) {
                courseID = match.int("id")
            }
        }
        self.issuedBy = student.string("issued_by").isEmpty ? issuedBy : student.string("issued_by")
    }

    var figures: AdmissionFigures {
        NBFinancials.admission(amount: NBFinancials.decimal(admissionAmount),
                               discount: NBFinancials.decimal(discountAmount),
                               advance: NBFinancials.decimal(advanceAmount))
    }

    func payload(editing: Bool, selectableCourseIDs: Set<Int>) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "name": .string(name.trimmingCharacters(in: .whitespaces)),
            "admission_no": .string(admissionNo.trimmingCharacters(in: .whitespaces)),
            "father_name": .string(fatherName), "mother_name": .string(motherName),
            "phone": .string(phone), "email": .string(email), "address": .string(address),
            "temporary_address": .string(temporaryAddress), "citizenship": .string(citizenship),
            "dob": .string(dob), "blood_group": .string(bloodGroup), "medical_notes": .string(medicalNotes),
            "license_category": .string(licenseCategory), "package_name": .string(packageName),
            "admission_amount": NBFinancials.jsonNumber(figures.amount),
            "discount_amount": NBFinancials.jsonNumber(figures.discount),
            "final_amount": NBFinancials.jsonNumber(figures.final),
            "advance_amount": NBFinancials.jsonNumber(figures.paid),
            "guardian": .string(guardian), "emergency_contact": .string(emergencyContact),
            "custom_bill_no": .string(customBillNo), "admission_date": .string(admissionDate),
            "status": .string(status), "notes": .string(Self.boundedNotes(notes))
        ]
        // A historical tombstone stays selected for display, but an unrelated
        // student edit must not try to reassign that retired package.
        if courseID > 0 && selectableCourseIDs.contains(courseID) { body["course_id"] = .number(Double(courseID)) }
        // Keep an unchanged historical package label on unrelated PATCHes so the
        // server does not try to reselect a package that is no longer selectable.
        if !editing || courseID > 0 || packageName != student?.string("package_name") {
            body["package_name"] = .string(packageName)
        }
        // Reference pickers use 0 for None; PATCH must include it so an assignment can be cleared.
        if editing {
            body["instructor_id"] = .number(Double(max(0, instructorID)))
        } else if instructorID > 0 {
            body["instructor_id"] = .number(Double(instructorID))
        }
        if !photoBase64.isEmpty { body["photo_base64"] = .string(photoBase64) }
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
    @State private var photoItem: PhotosPickerItem?
    @State private var validation = ""
    @State private var saving = false

    private var language: AppLanguage { preferences.language }
    private var courses: [[String: JSONValue]] { repository.rows(.courses).compactMap { $0.objectValue } }
    private var courseOptions: [[String: JSONValue]] { CoursePackagePolicy.referenceRecords(courses, selectedID: draft.courseID) }
    private var selectableCourseIDs: Set<Int> { Set(CoursePackagePolicy.selectableRecords(courses).map { $0.int("id") }) }
    private var instructors: [[String: JSONValue]] { repository.instructorReferences.compactMap { $0.objectValue } }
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
                NativeTextField(title: L10n.string("common.name", language: language), text: $draft.name, required: true)
                NativeTextField(title: L10n.string("students.admission_no", language: language), text: $draft.admissionNo, capitalization: .never)
                NativeTextField(title: L10n.string("students.father_name", language: language), text: $draft.fatherName)
                NativeTextField(title: L10n.string("students.mother_name", language: language), text: $draft.motherName)
                NativeTextField(title: L10n.string("common.phone", language: language), text: $draft.phone, keyboard: .phonePad, capitalization: .never)
                NativeTextField(title: L10n.string("students.emergency_contact", language: language), text: $draft.emergencyContact, keyboard: .phonePad, capitalization: .never)
                NativeTextField(title: L10n.string("common.email", language: language), text: $draft.email, keyboard: .emailAddress, capitalization: .never, content: .emailAddress)
                NativeDateField(title: L10n.string("students.dob", language: language), text: $draft.dob)
                Picker(L10n.string("students.blood_group", language: language), selection: $draft.bloodGroup) {
                    Text(L10n.string("common.none", language: language)).tag("")
                    ForEach(["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"], id: \.self) { Text($0).tag($0) }
                }
                NativeTextField(title: L10n.string("students.citizenship", language: language), text: $draft.citizenship)
                NativeTextField(title: L10n.string("common.address", language: language), text: $draft.address, multiline: true)
                NativeTextField(title: L10n.string("students.temporary_address", language: language), text: $draft.temporaryAddress, multiline: true)
                NativeTextField(title: L10n.string("students.guardian", language: language), text: $draft.guardian)
                Picker(L10n.string("students.license_category", language: language), selection: $draft.licenseCategory) {
                    Text(L10n.string("common.none", language: language)).tag("")
                    ForEach(["A (Motorcycle)", "B (Car/Jeep)", "C (Truck)", "D (Bus)", "E (Scooter)", "F (Other)"], id: \.self) { Text($0).tag($0) }
                }
                NativeTextField(title: L10n.string("students.medical_notes", language: language), text: $draft.medicalNotes, multiline: true)
                NativeTextField(title: L10n.string("students.general_notes", language: language), text: $draft.notes, multiline: true)
                    .onChange(of: draft.notes) { value in
                        draft.notes = AdmissionDraft.boundedNotes(value)
                    }
            }
            Section(L10n.string("students.photo", language: language)) {
                PhotosPicker(selection: $photoItem, matching: .images, photoLibrary: .shared()) {
                    Label(L10n.string("students.add_photo", language: language), systemImage: "photo.badge.plus")
                }
                if let data = Data(base64Encoded: draft.photoBase64), let image = UIImage(data: data) {
                    Image(uiImage: image).resizable().scaledToFit().frame(maxHeight: 180).clipShape(RoundedRectangle(cornerRadius: 14))
                }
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
                Picker(L10n.string("students.instructor", language: language), selection: $draft.instructorID) {
                    Text(L10n.string("common.none", language: language)).tag(0)
                    ForEach(identifiedRecords(instructors)) { item in
                        let instructor = item.record
                        Text(instructor.string("name").isEmpty ? "ID #\(instructor.int("id"))" : instructor.string("name"))
                            .tag(instructor.int("id"))
                    }
                    if draft.instructorID > 0 && !instructors.contains(where: { $0.int("id") == draft.instructorID }) {
                        Text("ID #\(draft.instructorID)").tag(draft.instructorID)
                    }
                }
                DecimalField(title: L10n.string("students.admission_amount", language: language), text: $draft.admissionAmount)
                DecimalField(title: L10n.string("common.discount", language: language), text: $draft.discountAmount)
                FinancialSummaryRow(key: "common.final", amount: draft.figures.final, emphasized: true)
                DecimalField(title: L10n.string("common.advance", language: language), text: $draft.advanceAmount)
                FinancialSummaryRow(key: "common.paid", amount: draft.figures.paid)
                FinancialSummaryRow(key: "common.due", amount: draft.figures.due)
                NativeDateField(title: L10n.string("students.admission_date", language: language), text: $draft.admissionDate)
                NativeTextField(title: L10n.string("students.custom_bill_no", language: language), text: $draft.customBillNo, capitalization: .never)
                if editing {
                    Picker(L10n.string("common.status", language: language), selection: $draft.status) {
                        ForEach(["Active", "Archived", "Completed"], id: \.self) { Text($0).tag($0) }
                    }
                }
            }
            Section {
                LabeledContent(L10n.string("common.issued_by", language: language), value: draft.issuedBy)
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
        .task {
            await repository.loadDependencies([.courses])
            await repository.loadInstructorReferences()
        }
        .onChange(of: photoItem?.itemIdentifier) { _ in
            guard let item = photoItem else { return }
            Task {
                if let data = try? await item.loadTransferable(type: Data.self), let image = UIImage(data: data) {
                    draft.photoBase64 = compressedPhoto(image).base64EncodedString()
                }
            }
        }
    }

    private func save() async {
        let digits = draft.phone.filter(\.isNumber)
        let emergency = draft.emergencyContact.filter(\.isNumber)
        guard !draft.name.trimmingCharacters(in: .whitespaces).isEmpty else { validation = L10n.string("validation.name", language: language); return }
        guard digits.isEmpty || digits.count == 10, emergency.isEmpty || emergency.count == 10 else { validation = L10n.string("validation.phone", language: language); return }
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

    private func compressedPhoto(_ image: UIImage) -> Data {
        let scale = min(1, 1600 / max(image.size.width, image.size.height))
        let size = CGSize(width: image.size.width * scale, height: image.size.height * scale)
        UIGraphicsImageRenderer(size: size).jpegData(withCompressionQuality: 0.72) { context in
            image.draw(in: CGRect(origin: .zero, size: size))
        }
    }
}
