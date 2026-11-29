import SwiftUI
import UIKit

struct CourseListView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @State private var search = ""

    private var language: AppLanguage { preferences.language }
    private var courses: [[String: JSONValue]] {
        repository.rows(.courses).compactMap(\.objectValue).filter {
            search.isEmpty || $0.string("name").localizedCaseInsensitiveContains(search)
        }
    }

    var body: some View {
        List {
            if repository.sections[ERPSection.courses.rawValue]?.fromOfflineCache == true { OfflineBanner(visible: true) }
            ForEach(identifiedRecords(courses)) { item in
                let course = item.record
                NavigationLink { RecordDetailView(record: course, metadata: BuiltInMetadata.courses, repository: repository, replay: replay, canEdit: canEdit) } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "book.closed.fill").font(.title2).foregroundStyle(NativeTheme.accent)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(course.string("name")).font(.headline)
                            Text("\(course.string("type")) · \(L10n.string("courses.duration", language: language)): \(course.int("duration_days"))")
                                .font(.caption).foregroundStyle(.secondary)
                            Text(course.string("description")).font(.caption2).foregroundStyle(.secondary).lineLimit(2)
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 4) {
                            Text(MoneyFormatter.string(NBFinancials.decimal(course["fee"]), language: language))
                                .font(.subheadline.weight(.bold))
                            Text(course.bool("deleted") ? L10n.string("courses.deleted", language: language) : (course.bool("active") ? L10n.string("common.active", language: language) : L10n.string("common.status", language: language)))
                                .font(.caption2).foregroundStyle(course.bool("active") && !course.bool("deleted") ? NativeTheme.success : .secondary)
                        }
                    }
                }
            }
            if courses.isEmpty { NativeEmptyState(L10n.string("common.no_records", language: language), systemImage: "book.closed") }
        }
        .listStyle(.insetGrouped)
        .searchable(text: $search, prompt: L10n.string("common.search", language: language))
        .navigationTitle(L10n.string("courses.title", language: language))
        .toolbar {
            if canEdit {
                ToolbarItem(placement: .navigationBarTrailing) {
                    NavigationLink { DynamicRecordForm(metadata: BuiltInMetadata.courses, repository: repository, replay: replay) } label: {
                        Image(systemName: "plus.circle.fill")
                    }
                }
            }
            ToolbarItem(placement: .navigationBarTrailing) {
                NativeExportMenu(text: recordsExportText(BuiltInMetadata.courses, courses, issuedBy: replay.issuedByForCurrentSession, language: language))
            }
        }
        .task { await repository.load(.courses) }
        .refreshable { await repository.load(.courses, force: true) }
        .onReceive(NotificationCenter.default.publisher(for: .erpDataChanged)) { _ in
            Task { await repository.load(.courses, force: true) }
        }
    }
}

struct RecordListView: View {
    @EnvironmentObject private var preferences: Preferences
    let section: ERPSection
    let metadata: EntityMetadata
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @State private var search = ""

    private var language: AppLanguage { preferences.language }
    private var effectiveMetadata: EntityMetadata { repository.metadata(metadata) }
    private var records: [[String: JSONValue]] {
        repository.rows(section).compactMap(\.objectValue).filter { record in
            guard !search.isEmpty else { return true }
            var haystack = [record[metadata.titleKeyPath]?.stringValue ?? ""] + metadata.subtitleKeyPaths.map { record[$0]?.stringValue ?? "" }
            if section == .attendance {
                haystack.append(record.string("check_in"))
                haystack.append(record.string("check_out"))
            }
            return haystack.contains { $0.localizedCaseInsensitiveContains(search) }
        }
    }
    private var referenceSections: [ERPSection] {
        var result: [ERPSection] = []
        let fields = effectiveMetadata.fields
        if fields.contains(where: { $0.kind == .student || $0.kind == .course }) { result.append(.students) }
        if fields.contains(where: { $0.kind == .course }) { result.append(.courses) }
        if fields.contains(where: { $0.key == "instructor_id" }) { result.append(.instructors) }
        if fields.contains(where: { $0.key == "vehicle_id" }) { result.append(.vehicles) }
        return result
    }

    var body: some View {
        List {
            if repository.sections[section.rawValue]?.fromOfflineCache == true { OfflineBanner(visible: true) }
            ForEach(identifiedRecords(records)) { item in
                let record = item.record
                NavigationLink {
                    RecordDetailView(record: record, metadata: metadata, repository: repository, replay: replay, canEdit: canEdit)
                } label: {
                    HStack(spacing: 12) {
                        Image(systemName: section.symbol).font(.title2).foregroundStyle(NativeTheme.accent)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(record[metadata.titleKeyPath]?.stringValue ?? L10n.string("common.no_records", language: language))
                                .font(.headline)
                            ForEach(metadata.subtitleKeyPaths, id: \.self) { key in
                                if let value = record[key]?.stringValue, !value.isEmpty {
                                    Text(value).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        Spacer()
                        if let value = primaryValue(record) {
                            Text(value).font(.subheadline.weight(.semibold))
                        }
                    }
                }
            }
            if records.isEmpty { NativeEmptyState(L10n.string("common.no_records", language: language), systemImage: section.symbol) }
        }
        .listStyle(.insetGrouped)
        .searchable(text: $search, prompt: L10n.string("common.search", language: language))
        .navigationTitle(L10n.string(metadata.titleKey, language: language))
        .toolbar {
            if canEdit && effectiveMetadata.supportsCreate {
                ToolbarItem(placement: .navigationBarTrailing) {
                    NavigationLink { DynamicRecordForm(metadata: metadata, repository: repository, replay: replay) } label: {
                        Image(systemName: "plus.circle.fill")
                    }
                }
            }
            ToolbarItem(placement: .navigationBarTrailing) {
                NativeExportMenu(text: recordsExportText(metadata, records, issuedBy: replay.issuedByForCurrentSession, language: language))
            }
        }
        .task {
            for reference in referenceSections { await repository.load(reference) }
            await repository.load(section)
        }
        .refreshable {
            for reference in referenceSections { await repository.load(reference, force: true) }
            await repository.load(section, force: true)
        }
    }

    private func primaryValue(_ record: [String: JSONValue]) -> String? {
        let preferred = ["amount", "total_fee", "balance", "fee", "due_total", "salary", "cost", "total_price", "unit_price"]
        for key in preferred + metadata.listFieldKeys {
            guard let value = record[key], let field = effectiveMetadata.fields.first(where: { $0.key == key }) else { continue }
            if field.money { return MoneyFormatter.string(NBFinancials.decimal(value), language: language) }
            if let boolean = value.boolValue { return L10n.string(boolean ? "common.yes" : "common.no", language: language) }
            if let text = value.stringValue, !text.isEmpty { return text }
        }
        return nil
    }
}

struct RecordDetailView: View {
    @EnvironmentObject private var preferences: Preferences
    let record: [String: JSONValue]
    let metadata: EntityMetadata
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEdit = false
    @Environment(\.dismiss) private var dismiss
    @State private var confirmDelete = false
    @State private var deleting = false
    @State private var actionMessage = ""

    private var language: AppLanguage { preferences.language }
    private var effectiveMetadata: EntityMetadata { repository.metadata(metadata) }
    private var title: String { record[metadata.titleKeyPath]?.stringValue ?? L10n.string(metadata.titleKey, language: language) }

    var body: some View {
        Form {
            Section {
                ForEach(effectiveMetadata.fields.filter { $0.key != "issued_by" && !$0.sensitive }, id: \.key) { field in
                    detailRow(field)
                }
                if metadata.id == "courses" && record.bool("deleted") {
                    LabeledContent(L10n.string("common.status", language: language),
                                   value: L10n.string("courses.deleted", language: language))
                }
            }
            Section {
                NativeExportActions(text: NativeExport.recordText(title: title, metadata: effectiveMetadata,
                                                                  record: record, language: language))
            }
            if canEdit && effectiveMetadata.supportsUpdate && !(metadata.id == "courses" && record.bool("deleted")) {
                Section {
                    NavigationLink(L10n.string("common.edit", language: language)) {
                        DynamicRecordForm(metadata: metadata, record: record, repository: repository, replay: replay)
                    }
                }
            }
            if canEdit && metadata.id == "courses" && !record.bool("deleted") {
                Section {
                    Button(role: .destructive) {
                        confirmDelete = true
                    } label: {
                        HStack {
                            if deleting { ProgressView() }
                            LocalizedText("common.delete").frame(maxWidth: .infinity)
                        }
                    }
                    .disabled(deleting)
                }
            }
            FormMessage(message: actionMessage)
            Section { LabeledContent(L10n.string("common.issued_by", language: language), value: record.string("issued_by")) }
        }
        .navigationTitle(title)
        .confirmationDialog(L10n.string("common.delete", language: language), isPresented: $confirmDelete, titleVisibility: .visible) {
            Button(L10n.string("common.delete", language: language), role: .destructive) {
                Task { await deleteCourse() }
            }
            Button(L10n.string("common.cancel", language: language), role: .cancel) {}
        } message: {
            Text(L10n.string("courses.delete_message", language: language))
        }
    }

    private func deleteCourse() async {
        guard metadata.id == "courses", let id = record["id"]?.intValue, id > 0, !record.bool("deleted") else { return }
        deleting = true
        defer { deleting = false }
        do {
            let descriptor = try MutationDescriptor(kind: .course,
                                                    title: L10n.string("common.delete", language: language),
                                                    method: "DELETE", path: "/api/courses/\(id)", body: [:])
            _ = try await replay.enqueue(descriptor)
            await replay.replayForeground()
            await repository.load(.courses, force: true)
            dismiss()
        } catch {
            actionMessage = error.localizedDescription
        }
    }

    @ViewBuilder private func detailRow(_ field: FormField) -> some View {
        switch field.kind {
        case .permissions:
            if let permissions = record["permissions"]?.objectValue {
                let labels = permissions.keys.sorted().filter { permissions[$0]?.boolValue == true }
                    .map { L10n.string("permission.\($0)", language: language) }.joined(separator: ", ")
                LabeledContent(L10n.string(field.labelKey, language: language), value: labels)
            }
        case .toggle:
            LabeledContent(L10n.string(field.labelKey, language: language),
                           value: record.bool(field.key) ? L10n.string("common.yes", language: language) : L10n.string("common.no", language: language))
        case .number:
            LabeledContent(L10n.string(field.labelKey, language: language),
                           value: field.money ? MoneyFormatter.string(NBFinancials.decimal(record[field.key]), language: language) : record.string(field.key))
        case .student:
            let id = record.int(field.key)
            let cachedName = repository.rows(.students).compactMap(\.objectValue).first { $0.int("id") == id }?.string("name") ?? ""
            let name = record.string("student_name").isEmpty ? (cachedName.isEmpty ? record.string(field.key) : cachedName) : record.string("student_name")
            LabeledContent(L10n.string(field.labelKey, language: language), value: name)
        case .course:
            let name = record.string("course_name").isEmpty ? record.string(field.key) : record.string("course_name")
            LabeledContent(L10n.string(field.labelKey, language: language), value: name)
        default:
            LabeledContent(L10n.string(field.labelKey, language: language), value: record.string(field.key))
        }
    }
}

struct DynamicRecordForm: View {
    @EnvironmentObject private var preferences: Preferences
    let metadata: EntityMetadata
    var record: [String: JSONValue]? = nil
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    @Environment(\.dismiss) private var dismiss
    @State private var values: [String: JSONValue]
    @State private var validation = ""
    @State private var saving = false
    @State private var selectedCourseID = 0

    private var language: AppLanguage { preferences.language }
    private var editing: Bool { record != nil }
    private var effectiveMetadata: EntityMetadata { repository.metadata(metadata) }
    private var fields: [FormField] { effectiveMetadata.fieldsFor(editing: editing) }
    private var courseRecords: [[String: JSONValue]] { repository.rows(.courses).compactMap(\.objectValue) }
    private var supported: Bool { editing ? effectiveMetadata.supportsUpdate : effectiveMetadata.supportsCreate }
    private var referenceSections: [ERPSection] {
        var result: [ERPSection] = []
        if fields.contains(where: { $0.kind == .student || $0.kind == .course }) { result.append(.students) }
        if metadata.id == "courses" || fields.contains(where: { $0.kind == .course }) { result.append(.courses) }
        if fields.contains(where: { $0.key == "instructor_id" }) { result.append(.instructors) }
        if fields.contains(where: { $0.key == "vehicle_id" }) { result.append(.vehicles) }
        return result
    }

    init(metadata: EntityMetadata, record: [String: JSONValue]? = nil,
         repository: ERPRepository, replay: ReplayController) {
        self.metadata = metadata
        self.record = record
        self.repository = repository
        self.replay = replay
        _values = State(initialValue: Self.initialValues(metadata.fields, record: record))
        _selectedCourseID = State(initialValue: 0)
    }

    private static func initialValues(_ fields: [FormField], record: [String: JSONValue]?) -> [String: JSONValue] {
        var result: [String: JSONValue] = [:]
        for field in fields {
            switch field.kind {
            case .toggle:
                result[field.key] = .bool(record?.bool(field.key) ?? (field.key == "active"))
            case .date:
                result[field.key] = .string(record == nil ? NBDate.string(Date()) : (record?.string(field.key) ?? ""))
            case .time:
                result[field.key] = .string(record == nil ? "09:00" : (record?.string(field.key) ?? ""))
            case .picker:
                result[field.key] = .string(record?.string(field.key) ?? field.options.first ?? "")
            case .number, .integer, .student, .course:
                result[field.key] = record?[field.key] ?? .string("")
            case .permissions:
                result[field.key] = record?[field.key] ?? .object([:])
            default:
                result[field.key] = .string(record?.string(field.key) ?? "")
            }
        }
        return result
    }

    var body: some View {
        Form {
            ForEach(fields, id: \.key) { field in
                if !field.readOnly { fieldControl(field) }
            }
            Section { LabeledContent(L10n.string("common.issued_by", language: language), value: record?.string("issued_by") ?? replay.issuedByForCurrentSession) }
            FormMessage(message: validation)
            if supported {
                Section {
                    Button {
                        Task { await save() }
                    } label: {
                        HStack {
                            if saving { ProgressView() }
                            LocalizedText(editing ? "common.save" : "common.create").frame(maxWidth: .infinity)
                        }
                    }.disabled(saving)
                }
            }
        }
        .navigationTitle(L10n.string(editing ? "common.edit" : metadata.titleKey, language: language))
        .task { await repository.loadDependencies(referenceSections) }
    }

    @ViewBuilder private func fieldControl(_ field: FormField) -> some View {
        let title = L10n.string(field.labelKey, language: language)
        switch field.kind {
        case .multiline:
            NativeTextField(title: title, text: textBinding(field.key), required: field.required, multiline: true)
        case .number:
            DecimalField(title: title, text: textBinding(field.key))
        case .student:
            StudentReferenceField(title: title, value: jsonBinding(field.key),
                                  initialName: record?.string("student_name") ?? "", repository: repository)
        case .course:
            referenceControl(title: title, field: field, section: .courses, titleKey: "name")
        case .integer:
            if field.key == "instructor_id" {
                referenceControl(title: title, field: field, section: .instructors, titleKey: "name")
            } else if field.key == "vehicle_id" {
                referenceControl(title: title, field: field, section: .vehicles, titleKey: "reg_no")
            } else if metadata.id == "courses" && field.key == "duration_days" && !editing {
                LabeledContent(title, value: values.string(field.key).isEmpty ? "—" : values.string(field.key))
            } else {
                NativeTextField(title: title, text: textBinding(field.key), required: field.required, keyboard: .numberPad, capitalization: .never)
            }
        case .date:
            NativeDateField(title: title, text: textBinding(field.key))
        case .time:
            NativeTimeField(title: title, text: textBinding(field.key))
        case .email:
            NativeTextField(title: title, text: textBinding(field.key), required: field.required, keyboard: .emailAddress, capitalization: .never, content: .emailAddress)
        case .phone:
            NativeTextField(title: title, text: textBinding(field.key), required: field.required, keyboard: .phonePad, capitalization: .never)
        case .toggle:
            Toggle(title, isOn: toggleBinding(field.key))
        case .picker:
            Picker(title, selection: pickerBinding(field.key, options: field.options)) {
                if !field.options.contains(values.string(field.key)) { Text(values.string(field.key)).tag(values.string(field.key)) }
                ForEach(field.options, id: \.self) { Text($0).tag($0) }
            }
        case .permissions:
            PermissionsEditor(values: permissionsBinding(field.key))
        case .text:
            if metadata.id == "courses" && field.key == "name" {
                courseNameControl(title: title)
            } else if metadata.id == "courses" && field.key == "type" {
                LabeledContent(title, value: record?.string("type") ?? values.string(field.key))
            } else if field.sensitive {
                SecureField(title, text: textBinding(field.key))
            } else {
                NativeTextField(title: title, text: textBinding(field.key), required: field.required, capitalization: field.key == "username" ? .never : .sentences)
            }
        }
    }

    @ViewBuilder private func courseNameControl(title: String) -> some View {
        if editing {
            LabeledContent(title, value: record?.string("name") ?? "")
        } else {
            let options = CoursePackagePolicy.selectableRecords(courseRecords)
            Picker(title, selection: $selectedCourseID) {
                Text(L10n.string("validation.package", language: language)).tag(0)
                ForEach(identifiedRecords(options)) { item in
                    let course = item.record
                    Text(course.string("name")).tag(course.int("id"))
                }
            }
            .onChange(of: selectedCourseID) { id in
                selectCourse(id)
            }
        }
    }

    private func selectCourse(_ id: Int) {
        guard let course = CoursePackagePolicy.selectedRecord(id: id, records: courseRecords) else {
            values["name"] = .string("")
            values["type"] = .string("")
            values["duration_days"] = .string("")
            return
        }
        values["name"] = .string(course.string("name"))
        values["type"] = .string(course.string("type"))
        values["duration_days"] = course["duration_days"] ?? .string("")
        values["fee"] = course["fee"] ?? .string("0")
        values["description"] = course["description"] ?? .string("")
    }

    @ViewBuilder private func referenceControl(title: String, field: FormField, section: ERPSection, titleKey: String) -> some View {
        let allOptions = repository.rows(section).compactMap(\.objectValue)
        let current = values[field.key]?.intValue ?? 0
        let options = section == .courses
            ? CoursePackagePolicy.referenceRecords(allOptions, selectedID: current)
            : allOptions
        if options.isEmpty && section != .courses {
            NativeTextField(title: title, text: textBinding(field.key), required: field.required,
                            keyboard: .numberPad, capitalization: .never)
        } else {
            Picker(title, selection: integerBinding(field.key)) {
                Text(L10n.string("common.none", language: language)).tag(0)
                ForEach(identifiedRecords(options)) { item in
                    let option = item.record
                    let selected = option.int("id") == current
                    let historicalLabel = option.bool("deleted") || !CoursePackagePolicy.isSelectable(option)
                    Text(historicalLabel && selected && !option.bool("deleted")
                         ? "\(option.string(titleKey)) (\(L10n.string("common.status", language: language)))"
                         : (option.string(titleKey).isEmpty ? "ID #\(option.int("id"))" : option.string(titleKey)))
                        .tag(option.int("id"))
                        .disabled(section == .courses && !CoursePackagePolicy.isSelectable(option))
                }
                if current > 0 && !allOptions.contains(where: { $0.int("id") == current }) {
                    let courseName = record?.string("course_name") ?? ""
                    let historicalName = courseName.isEmpty ? (record?.string("package_name") ?? "") : courseName
                    Text(historicalName.isEmpty ? "ID #\(current)" : historicalName)
                        .tag(current)
                        .disabled(section == .courses)
                }
            }
        }
    }

    private func jsonBinding(_ key: String) -> Binding<JSONValue> {
        Binding(get: { values[key] ?? .string("") }, set: { values[key] = $0 })
    }

    private func textBinding(_ key: String) -> Binding<String> {
        Binding(get: { values.string(key) }, set: { values[key] = .string($0) })
    }

    private func integerBinding(_ key: String) -> Binding<Int> {
        Binding(get: { values[key]?.intValue ?? 0 }, set: { values[key] = .number(Double($0)) })
    }

    private func toggleBinding(_ key: String) -> Binding<Bool> {
        Binding(get: { values.bool(key) }, set: { values[key] = .bool($0) })
    }

    private func pickerBinding(_ key: String, options: [String]) -> Binding<String> {
        Binding(get: { values.string(key) }, set: { values[key] = .string($0) })
    }

    private func permissionsBinding(_ key: String) -> Binding<[String: Bool]> {
        Binding(get: { values[key]?.objectValue?.compactMapValues { $0.boolValue } ?? [:] },
                set: { values[key] = .object($0.mapValues(JSONValue.bool)) })
    }

    private func save() async {
        guard supported else {
            validation = L10n.string("error.permission", language: language)
            return
        }
        let missing = FormPayload.missingRequired(fields: fields, values: values).filter { key in
            !(metadata.id == "courses" && !editing && ["name", "type", "duration_days"].contains(key))
        }
        let invalidNumbers = FormPayload.invalidNumericFields(fields: fields, values: values)
        guard missing.isEmpty else {
            validation = L10n.string("validation.required", language: language)
            return
        }
        guard invalidNumbers.isEmpty else {
            let invalidField = fields.first { invalidNumbers.contains($0.key) }
            let validationKey: String
            if invalidField?.key == "duration_days" {
                validationKey = "validation.duration"
            } else if invalidField?.kind == .student || invalidField?.kind == .course {
                validationKey = "validation.reference"
            } else {
                validationKey = "validation.number"
            }
            validation = L10n.string(validationKey, language: language)
            return
        }
        let body: [String: JSONValue]
        if metadata.id == "courses" {
            if editing {
                guard let record, let payload = CoursePackagePolicy.updatePayload(record: record, values: values) else {
                    validation = L10n.string("courses.deleted", language: language)
                    return
                }
                body = payload
            } else {
                guard let selected = CoursePackagePolicy.selectedRecord(id: selectedCourseID, records: courseRecords),
                      let payload = CoursePackagePolicy.createPayload(selected: selected, values: values) else {
                    validation = L10n.string("validation.package", language: language)
                    return
                }
                body = payload
            }
        } else {
            body = FormPayload.payload(fields: fields, values: values)
        }
        saving = true
        defer { saving = false }
        do {
            let path: String
            let method: String
            if editing, let id = record?["id"]?.intValue, let update = effectiveMetadata.updatePath(id: id) {
                path = update
                method = "PATCH"
            } else {
                path = effectiveMetadata.createPath
                method = "POST"
            }
            let kind: MutationKind
            switch metadata.id {
            case "courses": kind = .course
            case "expenses": kind = .expense
            case "scheduling": kind = .schedule
            case "users": kind = .user
            default: kind = .generic
            }
            let descriptor = try MutationDescriptor(kind: kind,
                                                    title: L10n.string(editing ? "common.edit" : metadata.titleKey, language: language),
                                                    method: method, path: path, body: body)
            _ = try await replay.enqueue(descriptor)
            dismiss()
        } catch { validation = error.localizedDescription }
    }
}

struct PermissionsEditor: View {
    @EnvironmentObject private var preferences: Preferences
    @Binding var values: [String: Bool]

    var body: some View {
        Section {
            ForEach(BuiltInMetadata.permissionKeys, id: \.self) { key in
                Toggle(isOn: Binding(get: { values[key] ?? false }, set: { values[key] = $0 })) {
                    LocalizedText("permission.\(key)")
                }
            }
        } header: {
            Text(L10n.string("common.permissions", language: preferences.language))
        } footer: {
            LocalizedText("users.permissions_footer")
        }
    }
}

struct StudentReferenceField: View {
    @EnvironmentObject private var preferences: Preferences
    @Binding var value: JSONValue
    let title: String
    let initialName: String
    @ObservedObject var repository: ERPRepository
    @State private var query: String
    @State private var suggestions: [[String: JSONValue]] = []
    @State private var loading = false
    @State private var applyingSelection = false

    init(title: String, value: Binding<JSONValue>, initialName: String, repository: ERPRepository) {
        self.title = title
        self._value = value
        self.initialName = initialName
        self.repository = repository
        _query = State(initialValue: initialName)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            NativeTextField(title: title, text: $query, keyboard: .default, capitalization: .never)
            if loading { ProgressView().controlSize(.small) }
            if let id = value.intValue, id > 0 {
                Text("ID #\(id)").font(.caption).foregroundStyle(.secondary)
            }
            ForEach(identifiedRecords(Array(suggestions.prefix(8)))) { item in
                let suggestion = item.record
                Button {
                    applyingSelection = true
                    query = suggestion.string("label").isEmpty ? suggestion.string("name") : suggestion.string("label")
                    if let id = suggestion.int("id") { value = .number(Double(id)) }
                    DispatchQueue.main.async { applyingSelection = false }
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(suggestion.string("label").isEmpty ? suggestion.string("name") : suggestion.string("label"))
                            .foregroundStyle(NativeTheme.accent)
                        if !suggestion.string("meta").isEmpty {
                            Text(suggestion.string("meta")).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .onChange(of: query) { newValue in
            guard !applyingSelection else { return }
            let trimmed = newValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if let id = Int(trimmed), id > 0 {
                value = .number(Double(id))
            } else {
                value = .string("")
                if trimmed.isEmpty { suggestions = [] }
            }
        }
        .task(id: query) {
            let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return }
            try? await Task.sleep(nanoseconds: 250_000_000)
            guard !Task.isCancelled else { return }
            loading = true
            defer { loading = false }
            suggestions = await repository.studentSuggestions(trimmed)
        }
    }
}

private func recordsExportText(_ metadata: EntityMetadata, _ records: [[String: JSONValue]],
                               issuedBy: String, language: AppLanguage) -> String {
    let title = L10n.string(metadata.titleKey, language: language)
    return ([title] + records.map { NativeExport.recordText(title: $0[metadata.titleKeyPath]?.stringValue ?? title,
                                                            metadata: metadata, record: $0,
                                                            issuedBy: issuedBy, language: language) })
        .joined(separator: "\n\n")
}

struct NativeExportMenu: View {
    @EnvironmentObject private var preferences: Preferences
    let text: String
    @State private var printText: String?

    var body: some View {
        Menu {
            ShareLink(item: text) { LocalizedText("export.share") }
            Button { printText = text } label: { LocalizedText("export.print") }
        } label: {
            Image(systemName: "ellipsis.circle")
        }
        .accessibilityLabel(L10n.string("export.title", language: preferences.language))
        .sheet(item: $printText) { NativePrintScreen(text: $0) }
    }
}

struct NativeExportActions: View {
    @EnvironmentObject private var preferences: Preferences
    let text: String
    @State private var printText: String?

    var body: some View {
        HStack {
            ShareLink(item: text) { Label(L10n.string("export.share", language: preferences.language), systemImage: "square.and.arrow.up") }
            Spacer()
            Button { printText = text } label: { Label(L10n.string("export.print", language: preferences.language), systemImage: "printer") }
        }
        .sheet(item: $printText) { NativePrintScreen(text: $0) }
    }
}

private final class PrintHostingViewController: UIViewController {
    private let text: String

    init(text: String) {
        self.text = text
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("PrintHostingViewController does not support storyboards") }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        view.backgroundColor = .systemBackground
        let controller = UIPrintInteractionController.shared
        controller.printFormatter = UISimpleTextPrintFormatter(text: text)
        controller.present(from: view.bounds, in: view, animated: false, completionHandler: nil)
    }
}

private struct NativePrintScreen: UIViewControllerRepresentable {
    let text: String

    func makeUIViewController(context: Context) -> UIViewController { PrintHostingViewController(text: text) }
    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}

struct GlobalSearchView: View {
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    @State private var query = ""
    @State private var results: [ERPSearchResult] = []
    @State private var loading = false
    @State private var fromOfflineCache = false
    @State private var restored = false
    @State private var requestID = UUID()

    private var language: AppLanguage { preferences.language }

    var body: some View {
        List {
            if fromOfflineCache { OfflineBanner(visible: true) }
            if loading { Section { ProgressView().frame(maxWidth: .infinity) } }
            ForEach(results) { result in
                NavigationLink { searchDestination(result) } label: {
                    HStack(spacing: 12) {
                        Image(systemName: result.section.symbol).foregroundStyle(NativeTheme.accent)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(result.title).font(.headline)
                            if !result.subtitle.isEmpty { Text(result.subtitle).font(.caption).foregroundStyle(.secondary) }
                            Text(L10n.string(result.section.titleKey, language: language)).font(.caption2).foregroundStyle(.tertiary)
                        }
                    }
                }
            }
            if results.isEmpty && !loading {
                NativeEmptyState(query.isEmpty ? L10n.string("search.prompt", language: language)
                                               : L10n.string("search.no_results", language: language),
                                 systemImage: "magnifyingglass")
            }
        }
        .listStyle(.insetGrouped)
        .searchable(text: $query, prompt: L10n.string("search.hint", language: language))
        .onSubmit(of: .search) { Task { await performSearch(force: true) } }
        .navigationTitle(L10n.string("search.title", language: language))
        .task {
            guard !restored else { return }
            restored = true
            let response = await repository.restoreSearch()
            query = repository.lastSearchQuery
            results = response.results
            fromOfflineCache = response.fromOfflineCache
        }
        .task(id: query) {
            guard restored, !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                if query.isEmpty { results = []; fromOfflineCache = false }
                return
            }
            try? await Task.sleep(nanoseconds: 300_000_000)
            guard !Task.isCancelled else { return }
            await performSearch(force: false)
        }
    }

    private func performSearch(force: Bool) async {
        let id = UUID()
        requestID = id
        loading = true
        defer { if requestID == id { loading = false } }
        let response = await repository.search(query, force: force)
        guard requestID == id, !Task.isCancelled else { return }
        results = response.results
        fromOfflineCache = response.fromOfflineCache
    }

    @ViewBuilder private func searchDestination(_ result: ERPSearchResult) -> some View {
        let record = result.record.objectValue ?? [:]
        let canEdit = repository.currentUser.map(result.section.canWrite(as:)) == true
        if result.kind == "student" {
            StudentDetailView(student: record, repository: repository, replay: replay, canEdit: canEdit)
        } else if let metadata = BuiltInMetadata.forSection(result.section),
                  record[metadata.titleKeyPath]?.stringValue?.isEmpty == false {
            RecordDetailView(record: record, metadata: metadata, repository: repository, replay: replay, canEdit: canEdit)
        } else {
            switch result.section {
            case .students: StudentListView(repository: repository, replay: replay, canEdit: canEdit)
            case .courses: CourseListView(repository: repository, replay: replay, canEdit: canEdit)
            case .payments: PaymentListView(repository: repository, replay: replay, canEdit: canEdit)
            case .billing: InvoiceListView(repository: repository, replay: replay, canEdit: canEdit)
            default:
                if let metadata = BuiltInMetadata.forSection(result.section) {
                    RecordListView(section: result.section, metadata: metadata, repository: repository, replay: replay, canEdit: canEdit)
                }
            }
        }
    }
}

struct NativeSummaryView: View {
    @EnvironmentObject private var preferences: Preferences
    let section: ERPSection
    @ObservedObject var repository: ERPRepository
    @ObservedObject var replay: ReplayController
    var canEditPayments = false

    private var language: AppLanguage { preferences.language }
    private var object: [String: JSONValue] { repository.object(section)?.objectValue ?? [:] }
    private var records: [[String: JSONValue]] { repository.rows(section).compactMap(\.objectValue) }

    var body: some View {
        List {
            if repository.sections[section.rawValue]?.fromOfflineCache == true { OfflineBanner(visible: true) }
            switch section {
            case .statement: statementContent
            case .reports: reportsContent
            case .revenue, .profit: analyticsContent
            case .debtors: debtorsContent
            default: NativeEmptyState(L10n.string("summary.no_data", language: language), systemImage: section.symbol)
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle(L10n.string(section.titleKey, language: language))
        .toolbar {
            ToolbarItem(placement: .navigationBarTrailing) {
                NativeExportMenu(text: exportText)
            }
        }
        .task { await repository.load(section) }
        .refreshable { await repository.load(section, force: true) }
    }

    @ViewBuilder private var statementContent: some View {
        Section(L10n.string("summary.read_only", language: language)) {
            metric("summary.opening", money(object, "opening"))
            metric("summary.fees", money(object, "income", "fees"))
            metric("summary.other", money(object, "income", "other"))
            metric("summary.income", money(object, "income", "total"))
            metric("summary.expenses", money(object, "expenses"))
            metric("summary.net", money(object, "net"))
            metric("summary.closing", money(object, "closing"))
            metric("summary.receipts", plain(object, "receipts_count"))
            metric("summary.debtors", plain(object, "receivables", "debtors"))
            metric("summary.balance", money(object, "receivables", "total"))
            metric("summary.invoices", plain(object, "invoices", "count"))
            metric("summary.total", money(object, "invoices", "total"))
            metric("common.paid", money(object, "invoices", "paid"))
            metric("common.due", money(object, "invoices", "due"))
        }
        breakdownSection("summary.by_course", key: "by_course", showCount: true)
        breakdownSection("summary.by_method", key: "by_method")
        breakdownSection("summary.expense_categories", key: "expense_categories")
        Section(L10n.string("summary.top_debtors", language: language)) {
            ForEach(identifiedRecords(object["top_debtors"]?.arrayValue?.compactMap(\.objectValue) ?? [])) { item in
                let row = item.record
                VStack(alignment: .leading, spacing: 3) {
                    Text(row.string("name")).font(.subheadline.weight(.semibold))
                    Text([row.string("admission_no"), row.string("phone"), row.string("course_name")]
                        .filter { !$0.isEmpty }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Text(MoneyFormatter.string(NBFinancials.decimal(row["balance"]), language: language))
            }
        }
        Section(L10n.string("summary.daily", language: language)) {
            ForEach(Array((object["daily"]?.arrayValue ?? []).suffix(31).reversed()).enumerated(), id: \.offset) { _, row in
                VStack(alignment: .leading, spacing: 3) {
                    Text(row["date"]?.stringValue ?? "").font(.caption.weight(.semibold))
                    Text("\(L10n.string("summary.income", language: language)): \(money(row, "income")) · \(L10n.string("summary.expenses", language: language)): \(money(row, "expense"))")
                        .font(.caption2).foregroundStyle(.secondary)
                }
                Spacer()
                Text(MoneyFormatter.string(NBFinancials.decimal(row["net"]), language: language))
            }
        }
    }

    @ViewBuilder private var reportsContent: some View {
        Section(L10n.string("summary.read_only", language: language)) {
            metric("\(L10n.string("summary.today", language: language)) · \(L10n.string("summary.revenue", language: language))", money(object, "today_revenue"))
            metric("\(L10n.string("summary.today", language: language)) · \(L10n.string("summary.expenses", language: language))", money(object, "today_expenses"))
            metric("\(L10n.string("summary.month", language: language)) · \(L10n.string("summary.revenue", language: language))", money(object, "month_revenue"))
            metric("\(L10n.string("summary.year", language: language)) · \(L10n.string("summary.revenue", language: language))", money(object, "year_revenue"))
            metric("\(L10n.string("summary.year", language: language)) · \(L10n.string("summary.other", language: language))", money(object, "year_income"))
            metric("\(L10n.string("summary.year", language: language)) · \(L10n.string("summary.expenses", language: language))", money(object, "year_expenses"))
            metric("\(L10n.string("summary.year", language: language)) · \(L10n.string("summary.profit", language: language))", money(object, "year_profit"))
            metric("\(L10n.string("summary.lifetime", language: language)) · \(L10n.string("summary.revenue", language: language))", money(object, "lifetime_revenue"))
            metric("\(L10n.string("summary.lifetime", language: language)) · \(L10n.string("summary.other", language: language))", money(object, "lifetime_income"))
            metric("\(L10n.string("summary.lifetime", language: language)) · \(L10n.string("summary.expenses", language: language))", money(object, "lifetime_expenses"))
            metric("\(L10n.string("summary.lifetime", language: language)) · \(L10n.string("summary.profit", language: language))", money(object, "lifetime_profit"))
            metric("summary.active_students", plain(object, "active_students"))
            metric("summary.total_courses", plain(object, "total_courses"))
        }
        Section(L10n.string("summary.top_debtors", language: language)) {
            ForEach(identifiedRecords(object["top_outstanding"]?.arrayValue?.compactMap(\.objectValue) ?? [])) { item in
                let row = item.record
                Text(row.string("name"))
                Spacer()
                Text(MoneyFormatter.string(NBFinancials.decimal(row["balance"]), language: language))
            }
        }
    }

    @ViewBuilder private var analyticsContent: some View {
        ForEach(section == .revenue ? ["today", "month", "year", "previous_year", "lifetime"] : ["today", "month", "year", "lifetime"], id: \.self) { key in
            Section(periodLabel(key)) {
                let period = object[key]?.objectValue ?? [:]
                metric("summary.revenue", money(period, "revenue"))
                if section == .profit {
                    metric("summary.expenses", money(period, "expense"))
                    metric("summary.profit", money(period, "profit"))
                } else {
                    metric("summary.other", money(period, "other"))
                    metric("summary.income", money(period, "income"))
                }
            }
        }
        Section(L10n.string("summary.monthly_trend", language: language)) {
            ForEach(identifiedRecords(object["monthly"]?.arrayValue?.compactMap(\.objectValue) ?? [])) { item in
                let row = item.record
                Text(row.string("label"))
                Spacer()
                Text(MoneyFormatter.string(NBFinancials.decimal(row[section == .profit ? "net" : "income"]), language: language))
            }
        }
        if section == .revenue, let user = currentUser, ERPSection.payments.isVisible(to: user),
           let payments = object["recent_payments"]?.arrayValue, !payments.isEmpty {
            Section(L10n.string("summary.recent_payments", language: language)) {
                ForEach(Array(payments.enumerated()), id: \.offset) { _, payment in
                    NavigationLink(value: ERPSection.payments) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(payment.string("receipt_no").isEmpty ? payment.string("student_name") : payment.string("receipt_no"))
                            Text(payment.string("date")).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text(MoneyFormatter.string(NBFinancials.decimal(payment["amount"]), language: language))
                    }
                }
            }
        }
    }

    @ViewBuilder private var debtorsContent: some View {
        Section(L10n.string("summary.read_only", language: language)) {
            metric("summary.debtors", plain(object, "summary", "debtors"))
            metric("summary.balance", money(object, "summary", "total"))
            metric("summary.debtors", plain(object, "summary", "all_debtors"))
            metric("summary.balance", money(object, "summary", "all_total"))
            if canEditPayments {
                NavigationLink { PaymentFormView(repository: repository, replay: replay) } label: {
                    Label(L10n.string("payments.new", language: language), systemImage: "indianrupeisign.circle")
                }
            }
        }
        Section(L10n.string("nav.debtors", language: language)) {
            ForEach(identifiedRecords(records)) { item in
                let row = item.record
                DisclosureGroup {
                    detail("students.admission_no", row.string("admission_no"))
                    detail("common.phone", row.string("phone"))
                    detail("common.package", row.string("course_name"))
                    detail("summary.total", MoneyFormatter.string(NBFinancials.decimal(row["total_fee"]), language: language))
                    detail("field.deposit", MoneyFormatter.string(NBFinancials.decimal(row["deposit"]), language: language))
                    detail("common.paid", MoneyFormatter.string(NBFinancials.decimal(row["paid"]), language: language))
                    detail("common.date", row.string("last_payment"))
                } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(row.string("name")).font(.headline)
                        Text(row.string("course_name")).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Text(MoneyFormatter.string(NBFinancials.decimal(row["balance"]), language: language))
                        .font(.subheadline.weight(.semibold))
                }
            }
        }
    }

    private func breakdownSection(_ titleKey: String, key: String, showCount: Bool = false) -> some View {
        Section(L10n.string(titleKey, language: language)) {
            ForEach(identifiedRecords(object[key]?.arrayValue?.compactMap(\.objectValue) ?? [])) { item in
                let row = item.record
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.string("label"))
                    if showCount { Text("\(L10n.string("summary.count", language: language)): \(row.int("count"))").font(.caption).foregroundStyle(.secondary) }
                }
                Spacer()
                Text(MoneyFormatter.string(NBFinancials.decimal(row["amount"]), language: language))
            }
        }
    }

    private func metric(_ label: String, _ value: String) -> some View {
        LabeledContent(label, value: value)
    }

    private func detail(_ key: String, _ value: String) -> some View {
        LabeledContent(L10n.string(key, language: language), value: value)
    }

    private func periodLabel(_ key: String) -> String {
        switch key {
        case "today": return L10n.string("summary.today", language: language)
        case "month": return L10n.string("summary.month", language: language)
        case "year": return L10n.string("summary.year", language: language)
        case "previous_year": return L10n.string("summary.previous_year", language: language)
        default: return L10n.string("summary.lifetime", language: language)
        }
    }

    private func value(_ object: [String: JSONValue], _ keys: String...) -> JSONValue? {
        keys.reduce(Optional(object)) { $0?[$1] }
    }

    private func plain(_ object: [String: JSONValue], _ keys: String...) -> String {
        value(object, keys...)?.stringValue ?? "0"
    }

    private func money(_ object: [String: JSONValue], _ keys: String...) -> String {
        MoneyFormatter.string(NBFinancials.decimal(value(object, keys...)), language: language)
    }

    private var currentUser: ERPUser? { repository.currentUser }

    private var exportText: String {
        var entries: [(label: String, value: String)] = []
        switch section {
        case .statement:
            entries = [
                (L10n.string("summary.opening", language: language), money(object, "opening")),
                (L10n.string("summary.fees", language: language), money(object, "income", "fees")),
                (L10n.string("summary.other", language: language), money(object, "income", "other")),
                (L10n.string("summary.income", language: language), money(object, "income", "total")),
                (L10n.string("summary.expenses", language: language), money(object, "expenses")),
                (L10n.string("summary.net", language: language), money(object, "net")),
                (L10n.string("summary.closing", language: language), money(object, "closing")),
                (L10n.string("summary.receipts", language: language), plain(object, "receipts_count")),
                (L10n.string("summary.debtors", language: language), plain(object, "receivables", "debtors")),
                (L10n.string("summary.balance", language: language), money(object, "receivables", "total")),
                (L10n.string("summary.invoices", language: language), plain(object, "invoices", "count")),
                (L10n.string("summary.total", language: language), money(object, "invoices", "total")),
                (L10n.string("common.paid", language: language), money(object, "invoices", "paid")),
                (L10n.string("common.due", language: language), money(object, "invoices", "due"))
            ]
            appendBreakdown(&entries, "summary.by_course", key: "by_course", showCount: true)
            appendBreakdown(&entries, "summary.by_method", key: "by_method")
            appendBreakdown(&entries, "summary.expense_categories", key: "expense_categories")
        case .reports:
            let metrics: [(key: String, period: String, label: String)] = [
                ("today_revenue", "summary.today", "summary.revenue"),
                ("today_expenses", "summary.today", "summary.expenses"),
                ("month_revenue", "summary.month", "summary.revenue"),
                ("year_revenue", "summary.year", "summary.revenue"),
                ("year_income", "summary.year", "summary.other"),
                ("year_expenses", "summary.year", "summary.expenses"),
                ("year_profit", "summary.year", "summary.profit"),
                ("lifetime_revenue", "summary.lifetime", "summary.revenue"),
                ("lifetime_income", "summary.lifetime", "summary.other"),
                ("lifetime_expenses", "summary.lifetime", "summary.expenses"),
                ("lifetime_profit", "summary.lifetime", "summary.profit")
            ]
            for metric in metrics {
                entries.append(("\(L10n.string(metric.period, language: language)) · \(L10n.string(metric.label, language: language))", money(object, metric.key)))
            }
            entries.append((L10n.string("summary.active_students", language: language), plain(object, "active_students")))
            entries.append((L10n.string("summary.total_courses", language: language), plain(object, "total_courses")))
        case .revenue, .profit:
            for key in section == .revenue ? ["today", "month", "year", "previous_year", "lifetime"] : ["today", "month", "year", "lifetime"] {
                let period = object[key]?.objectValue ?? [:]
                entries.append(("\(periodLabel(key)) · \(L10n.string("summary.revenue", language: language))", money(period, "revenue")))
                entries.append(("\(periodLabel(key)) · \(L10n.string("summary.expenses", language: language))", money(period, "expense")))
                entries.append(("\(periodLabel(key)) · \(L10n.string("summary.profit", language: language))", money(period, "profit")))
            }
        case .debtors:
            entries.append((L10n.string("summary.debtors", language: language), plain(object, "summary", "debtors")))
            entries.append((L10n.string("summary.balance", language: language), money(object, "summary", "total")))
            for row in records {
                entries.append((row.string("name"), "\(row.string("admission_no")) · \(row.string("course_name")) · \(MoneyFormatter.string(NBFinancials.decimal(row["balance"]), language: language))"))
            }
        default: break
        }
        return NativeExport.summaryText(title: L10n.string(section.titleKey, language: language),
                                        entries: entries,
                                        issuedBy: replay.issuedByForCurrentSession, language: language)
    }

    private func appendBreakdown(_ entries: inout [(label: String, value: String)], _ titleKey: String,
                                 key: String, showCount: Bool = false) {
        for row in object[key]?.arrayValue?.compactMap(\.objectValue) ?? [] {
            var text = money(row, "amount")
            if showCount { text += " · \(L10n.string("summary.count", language: language)): \(row.int("count"))" }
            entries.append(("\(L10n.string(titleKey, language: language)) · \(row.string("label"))", text))
        }
    }
}
