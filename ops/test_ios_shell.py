from __future__ import annotations

import json
import plistlib
import re
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios-native"


def swift_lexical_errors(source: str) -> list[str]:
    """Check Swift code while skipping comments, strings, and interpolations."""
    errors: list[str] = []
    index = 0
    line = 1
    length = len(source)

    def advance(count: int = 1) -> None:
        nonlocal index, line
        for _ in range(count):
            if index < length and source[index] == "\n":
                line += 1
            index += 1

    def skip_line_comment() -> None:
        while index < length and source[index] != "\n":
            advance()

    def skip_block_comment() -> None:
        start_line = line
        depth = 0
        while index < length:
            if source.startswith("/*", index):
                depth += 1
                advance(2)
            elif source.startswith("*/", index):
                depth -= 1
                advance(2)
                if depth == 0:
                    return
            else:
                advance()
        errors.append(f"line {start_line}: unterminated block comment")

    def scan_string() -> None:
        start_line = line
        hashes = 0
        while index + hashes < length and source[index + hashes] == "#":
            hashes += 1
        opening = index + hashes
        multiline = source.startswith('"""', opening)
        advance(hashes + (3 if multiline else 1))
        closing = '"""' if multiline else '"' + "#" * hashes
        while index < length:
            if source.startswith(closing, index):
                advance(len(closing))
                return
            if source[index] == "\\":
                if index + 1 < length and source[index + 1] == "(":
                    advance(2)
                    scan_code(")")
                    continue
                escape_hashes = 0
                cursor = index + 1
                while cursor < length and source[cursor] == "#":
                    escape_hashes += 1
                    cursor += 1
                if hashes and escape_hashes >= hashes and cursor < length:
                    advance(2 + escape_hashes)  # Backslash, hashes, and escaped character.
                else:
                    advance(min(2, length - index))
                continue
            advance()
        errors.append(f"line {start_line}: unterminated string literal")

    def scan_code(interpolation_end: str | None = None) -> None:
        stack: list[tuple[str, int]] = []
        matching = {")": "(", "]": "[", "}": "{"}
        while index < length:
            if source.startswith("//", index):
                skip_line_comment()
                continue
            if source.startswith("/*", index):
                skip_block_comment()
                continue
            hashes = 0
            cursor = index
            while cursor < length and source[cursor] == "#":
                hashes += 1
                cursor += 1
            if cursor < length and source[cursor] == '"':
                scan_string()
                continue
            character = source[index]
            if character == "'":
                errors.append(f"line {line}: stray single quote outside a Swift string or comment")
                advance()
                continue
            if character in "([{":
                stack.append((character, line))
                advance()
                continue
            if character in matching:
                if not stack:
                    if interpolation_end == character:
                        advance()
                        return
                    errors.append(f"line {line}: unmatched '{character}'")
                elif stack[-1][0] == matching[character]:
                    stack.pop()
                else:
                    errors.append(f"line {line}: '{character}' does not match '{stack[-1][0]}'")
                advance()
                continue
            advance()
        if interpolation_end is not None:
            errors.append(f"line {line}: unterminated string interpolation")
        for opening, opening_line in stack:
            errors.append(f"line {opening_line}: unmatched '{opening}'")

    scan_code()
    return errors


def swift_localization_tables(source: str) -> dict[str, dict[str, str]]:
    tables: dict[str, dict[str, str]] = {}
    for language in ("english", "nepali"):
        match = re.search(
            rf'private static let {language}: \[String: String\] = \[(.*?)\n    \]',
            source, re.S,
        )
        if match is None:
            raise AssertionError(f"missing {language} localization table")
        tables[language] = dict(re.findall(r'^\s*"([^"]+)":\s*"([^"]*)"', match.group(1), re.M))
    return tables


class NativeIosContractTests(unittest.TestCase):
    def test_native_swiftui_app_has_no_browser_wrapper(self):
        app = (IOS / "App" / "NamasteBuddhaApp.swift").read_text(encoding="utf-8")
        self.assertIn("import SwiftUI", app)
        self.assertIn("@main", app)
        self.assertIn("struct NamasteBuddhaApp: App", app)
        for path in IOS.rglob("*.swift"):
            with self.subTest(path=path.relative_to(IOS)):
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("WKWebView", source)
                self.assertNotIn("UIWebView", source)
                self.assertNotIn("Capacitor", source)

    def test_xcode_project_and_plist_define_native_release(self):
        project = (IOS / "NamasteBuddha.xcodeproj" / "project.pbxproj").read_text(encoding="utf-8")
        self.assertIn("PBXFileSystemSynchronizedRootGroup", project)
        self.assertIn("path = App;", project)
        self.assertIn("path = Shared;", project)
        self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = com.namastebuddha.ios", project)
        self.assertIn("IPHONEOS_DEPLOYMENT_TARGET = 16.0", project)
        with (IOS / "Info.plist").open("rb") as handle:
            info = plistlib.load(handle)
        release = json.loads(
            (ROOT / "ops" / "published" / "update_manifest.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(info["CFBundleShortVersionString"], release["version_name"])
        self.assertEqual(info["CFBundleVersion"], str(release["version_code"]))
        self.assertIn("com.namastebuddha.ios.replay", info["BGTaskSchedulerPermittedIdentifiers"])
        self.assertEqual(info["CFBundleURLTypes"][0]["CFBundleURLSchemes"], ["namastebuddha"])
        self.assertIn("NSCameraUsageDescription", info)
        self.assertIn("NSLocalNetworkUsageDescription", info)

    def test_offline_data_and_session_use_protected_native_storage(self):
        database = (IOS / "App" / "Persistence" / "ERPDatabase.swift").read_text(encoding="utf-8")
        self.assertIn("sqlite3_open_v2", database)
        self.assertIn("BEGIN IMMEDIATE", database)
        self.assertIn("idempotency_key TEXT NOT NULL UNIQUE", database)
        self.assertIn("FileProtectionType.completeUntilFirstUserAuthentication", database)
        keychain = (IOS / "App" / "Persistence" / "KeychainSessionStore.swift").read_text(encoding="utf-8")
        self.assertIn("kSecClassGenericPassword", keychain)
        self.assertIn("kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly", keychain)

    def test_replay_is_durable_idempotent_and_background_capable(self):
        replay = (IOS / "App" / "ReplayController.swift").read_text(encoding="utf-8")
        registrar = (IOS / "App" / "ReplayController.swift").read_text(encoding="utf-8")
        client = (IOS / "App" / "Networking" / "SecureAPIClient.swift").read_text(encoding="utf-8")
        self.assertIn("replayForeground", replay)
        self.assertIn("BGProcessingTaskRequest", registrar)
        self.assertIn("BGTaskScheduler.shared.submit", registrar)
        self.assertIn("Idempotency-Key", client)
        self.assertIn("idempotencyKey: mutation.idempotencyKey", replay)

    def test_relay_journaled_queue_discard_is_atomic_and_fail_closed(self):
        database = (IOS / "App" / "Persistence" / "ERPDatabase.swift").read_text(encoding="utf-8")
        replay = (IOS / "App" / "ReplayController.swift").read_text(encoding="utf-8")
        models = (IOS / "Shared" / "NBModels.swift").read_text(encoding="utf-8")
        start = database.index("    public func discard(id: UUID")
        discard = database[start:database.index("\n    public func putSnapshot", start)]

        self.assertIn("try transaction", discard)
        self.assertIn("SELECT * FROM queue WHERE id=? AND fence=?", discard)
        self.assertIn("SELECT * FROM queue WHERE id=? AND state='fenced'", discard)
        self.assertIn("let current = try mutation(lookup)", discard)
        self.assertIn("guard current.state != .sending", discard)
        self.assertIn("RelayValidation.identifierValue(current.idempotencyKey", discard)
        self.assertIn("LEFT JOIN relay_ack_history", discard)
        self.assertIn("a.journal_id IS NULL", discard)
        self.assertIn("RelayJournalWrapper.decode", discard)
        self.assertIn("secret: enrollment.uploadSecret", discard)
        self.assertIn("now: enrollment.issuedAt", discard)
        self.assertIn("wrapper.journal.entries.contains(where: { $0.idempotencyKey == current.idempotencyKey })", discard)
        self.assertIn('code: "relay_journal_locked"', discard)
        self.assertIn('code: "relay_state_unavailable"', discard)
        self.assertLess(discard.index("RelayJournalWrapper.decode"), discard.index("DELETE FROM queue"))
        self.assertLess(discard.index("current.idempotencyKey"), discard.index("DELETE FROM queue"))
        self.assertNotIn("mutation.idempotencyKey", discard)
        self.assertNotIn("DELETE FROM relay_journals", discard)
        self.assertNotIn("UPDATE relay_sequences", discard)
        self.assertNotIn("putImmutable", discard)
        self.assertNotIn("public func discard(id: UUID, fence: IdentityFence?)", database)
        self.assertNotIn("try? await database.discard", replay)
        protocol = models[models.index("public protocol OutboxStore"):models.index("public enum ReplayEvent")]
        self.assertNotIn("func discard", protocol)

    def test_unacknowledged_relay_journal_query_covers_upload_marker_gap(self):
        database = (IOS / "App" / "Persistence" / "ERPDatabase.swift").read_text(encoding="utf-8")
        start = database.index("    public func discard(id: UUID")
        discard = database[start:database.index("\n    public func putSnapshot", start)]
        query = re.search(
            r"(SELECT j\.sequence,j\.journal_id,j\.remote_path,j\.wrapper\s+"
            r"FROM relay_journals j LEFT JOIN relay_ack_history a\s+"
            r"ON a\.fence=j\.fence AND a\.journal_id=j\.journal_id\s+"
            r"WHERE j\.fence=\? AND a\.journal_id IS NULL ORDER BY j\.sequence ASC)",
            discard, re.S,
        )
        self.assertIsNotNone(query)
        with sqlite3.connect(":memory:") as connection:
            connection.executescript("""
                CREATE TABLE relay_journals(
                    fence TEXT, sequence INTEGER, journal_id TEXT, remote_path TEXT, wrapper BLOB,
                    PRIMARY KEY(fence, sequence));
                CREATE TABLE relay_ack_history(
                    fence TEXT, journal_id TEXT, terminal_status TEXT, receipt BLOB,
                    PRIMARY KEY(fence, journal_id));
            """)
            connection.execute("INSERT INTO relay_journals VALUES('fence-a',1,'journal-a','path-a',X'00')")
            self.assertEqual(len(connection.execute(query.group(1), ("fence-a",)).fetchall()), 1)
            connection.execute("INSERT INTO relay_ack_history VALUES('fence-a','journal-a','applied',X'01')")
            self.assertEqual(connection.execute(query.group(1), ("fence-a",)).fetchall(), [])
            connection.execute("INSERT INTO relay_journals VALUES('fence-a',2,'journal-b','path-b',X'00')")
            connection.execute("INSERT INTO relay_journals VALUES('fence-b',1,'journal-c','path-c',X'00')")
            self.assertEqual(
                [row[1] for row in connection.execute(query.group(1), ("fence-a",)).fetchall()],
                ["journal-b"],
            )

    def test_relay_preparation_discard_and_credentials_share_a_local_only_gate(self):
        relay = (IOS / "App" / "Networking" / "RelayOutbox.swift").read_text(encoding="utf-8")
        replay = (IOS / "App" / "ReplayController.swift").read_text(encoding="utf-8")
        controller = (IOS / "App" / "Networking" / "OneDriveRelayController.swift").read_text(encoding="utf-8")

        def lock_closure(source: str) -> str:
            marker = source.index("RelayCredentialLock.shared.withLock")
            opening = source.index("{", marker)
            depth = 0
            for index in range(opening, len(source)):
                if source[index] == "{":
                    depth += 1
                elif source[index] == "}":
                    depth -= 1
                    if depth == 0:
                        return source[marker:index + 1]
            self.fail("unterminated credential-lock closure")

        self.assertIn("actor RelayCredentialLock", relay)
        self.assertIn("CheckedContinuation<Void, Never>", relay)
        self.assertIn("waiters.removeFirst().resume()", relay)
        self.assertIn("catch {\n            release()", relay)

        routed_start = relay.index("public struct RoutedMutationTransport")
        routed = relay[routed_start:]
        routed_lock = lock_closure(routed)
        self.assertIn("RelayOutboxCoordinator.prepare", routed_lock)
        self.assertLess(routed.index("RelayCredentialLock.shared.withLock"), routed.index("sendStored"))
        self.assertLess(routed.index("RelayCredentialLock.shared.withLock"), routed.index("live.send"))

        send_start = relay.index("    public func send(_ mutation: QueuedMutation, projection:")
        send = relay[send_start:relay.index("\n    // Callers hold RelayCredentialLock", send_start)]
        self.assertIn("try await Self.prepare", lock_closure(send))
        self.assertLess(send.index("RelayCredentialLock.shared.withLock"), send.index("sendStored"))

        discard_start = replay.index("    public func discard(_ mutation: QueuedMutation)")
        discard = replay[discard_start:replay.index("\n    }\n}", discard_start) + 6]
        discard_lock = lock_closure(discard)
        self.assertIn("keychain.enrollment(mutation.fence)", discard_lock)
        self.assertIn("database.discard", discard_lock)
        self.assertIn("catch let error as RelayError", discard)

        enroll = controller[controller.index("    public func enroll()"):controller.index("    public func rotateACKKey()")]
        enroll_lock = lock_closure(enroll)
        self.assertIn("hasPendingRelayJournals", enroll_lock)
        self.assertIn("keychain.write", enroll_lock)
        self.assertIn("== previousEnrollment", enroll_lock)
        self.assertLess(enroll.index("relayJSON"), enroll.index("RelayCredentialLock.shared.withLock"))
        self.assertLess(enroll.index("tokens.verifiedIdentity"), enroll.index("RelayCredentialLock.shared.withLock"))

        rotate = controller[controller.index("    public func rotateACKKey()"):controller.index("    public func disconnect()")]
        rotate_lock = lock_closure(rotate)
        self.assertIn("keychain.write", rotate_lock)
        self.assertIn("== enrollment", rotate_lock)
        self.assertLess(rotate.index("relayJSON"), rotate.index("RelayCredentialLock.shared.withLock"))

        disconnect = controller[controller.index("    public func disconnect()"):controller.index("    public func syncNow()")]
        disconnect_lock = lock_closure(disconnect)
        self.assertIn("hasPendingRelayJournals", disconnect_lock)
        self.assertIn("keychain.delete", disconnect_lock)
        self.assertIn("tokens.disconnect", disconnect_lock)

        for source in (routed_lock, lock_closure(send), discard_lock, enroll_lock, rotate_lock):
            for network_call in ("putImmutable", "files.get", "live.send", "sendStored", "relayJSON",
                                 "refreshIdentity", "verifiedIdentity", "client.raw"):
                self.assertNotIn(network_call, source)
        for network_call in ("relayJSON", "refreshIdentity", "verifiedIdentity", "client.raw", "putImmutable"):
            self.assertNotIn(network_call, disconnect_lock)

    def test_discard_refusal_is_visible_and_bilingual(self):
        replay = (IOS / "App" / "ReplayController.swift").read_text(encoding="utf-8")
        view = (IOS / "App" / "UI" / "OutboxView.swift").read_text(encoding="utf-8")
        localization = (IOS / "Shared" / "NBLocalization.swift").read_text(encoding="utf-8")
        self.assertIn("@Published public private(set) var discardErrorCode", replay)
        self.assertIn('discardErrorCode = error.code', replay)
        self.assertIn('code == "relay_journal_locked" ? "outbox.discard_locked" : "outbox.discard_failed"', view)
        tables = swift_localization_tables(localization)
        for language, entries in tables.items():
            with self.subTest(language=language):
                self.assertIn("outbox.discard_locked", entries)
                self.assertIn("outbox.discard_failed", entries)

    def test_discovery_is_protocol_checked_without_manual_address_entry(self):
        discovery = (IOS / "App" / "Networking" / "LANDiscovery.swift").read_text(encoding="utf-8")
        manager = (IOS / "App" / "Networking" / "ServerDiscoveryManager.swift").read_text(encoding="utf-8")
        policy = (IOS / "Shared" / "NBOriginPolicy.swift").read_text(encoding="utf-8")
        client = (IOS / "App" / "Networking" / "SecureAPIClient.swift").read_text(encoding="utf-8")
        self.assertIn("NAMASTE_BUDDHA_DISCOVER_V1", discovery)
        self.assertIn("health(origin: origin)", manager)
        self.assertIn('object["service"]?.stringValue == "namaste-buddha"', client)
        self.assertIn("namaste-buddha-updates.pages.dev/discovery.json", client)
        self.assertNotIn("trycloudflare.com", manager + client)
        self.assertNotIn("DeploymentConfiguration.publicOrigin", manager)
        self.assertIn("http", policy)
        self.assertIn("https", policy)

    def test_theme_language_and_permission_navigation_are_native(self):
        theme = (IOS / "App" / "Theme.swift").read_text(encoding="utf-8")
        localization = (IOS / "Shared" / "NBLocalization.swift").read_text(encoding="utf-8")
        shell = (IOS / "App" / "UI" / "MainShell.swift").read_text(encoding="utf-8")
        self.assertIn("case system, light, dark", theme)
        self.assertIn("preferredColorScheme(preferences.colorScheme)",
                      (IOS / "App" / "NamasteBuddhaApp.swift").read_text(encoding="utf-8"))
        self.assertIn('rawValue == "nepali" ? "नेपाली" : "English"', localization)
        self.assertIn("ERPSection.allCases.filter { $0.isVisible(to: user) }", shell)
        self.assertIn("NavigationStack", shell)

    def test_navigation_covers_all_shared_erp_sections(self):
        models = (IOS / "Shared" / "NBModels.swift").read_text(encoding="utf-8")
        start = models.index("public enum ERPSection")
        end = models.index("public var titleKey", start)
        cases = models[start:end]
        required = (
            "dashboard", "statement", "revenue", "profit", "search", "students",
            "courses", "services", "inquiries", "debtors", "enrollments", "payments",
            "billing", "expenses", "incomes", "attendance", "staffAttendance",
            "schedules", "licenseTests", "certificates", "instructors", "vehicles",
            "employees", "inventory", "assets", "reports", "notifications", "users",
            "auditLog", "scanner", "outbox", "settings",
        )
        for section in required:
            with self.subTest(section=section):
                self.assertIn(f"case {section}", cases)

    def test_swift_sources_pass_lexical_contract(self):
        metadata = (IOS / "Shared" / "NBFormMetadata.swift").read_text(encoding="utf-8")
        self.assertIn('FormField(key: "phone", kind: .phone)', metadata)
        for path in sorted(IOS.rglob("*.swift")):
            with self.subTest(path=path.relative_to(IOS)):
                source = path.read_text(encoding="utf-8")
                self.assertEqual(swift_lexical_errors(source), [])

    def test_swift_lexical_guard_rejects_the_reported_typo(self):
        single_quote = swift_lexical_errors('FormField(key: "phone", kind: .phone\')')
        self.assertTrue(any("stray single quote" in error for error in single_quote), single_quote)
        stray_double_quote = swift_lexical_errors('FormField(key: "phone", kind: .phone")')
        self.assertTrue(any("unterminated string" in error for error in stray_double_quote), stray_double_quote)

    def test_finance_edit_controls_use_explicit_permissions(self):
        shell = (IOS / "App" / "UI" / "MainShell.swift").read_text(encoding="utf-8")
        self.assertNotIn("isAdmin", shell)
        self.assertIn('canEditPayments: sessions.session?.user.permits("payments") == true', shell)
        self.assertIn('PaymentListView(repository: repository, replay: replay, canEdit: sessions.session?.user.permits("payments") == true)', shell)
        self.assertIn('InvoiceListView(repository: repository, replay: replay, canEdit: sessions.session?.user.permits("billing") == true)', shell)

    def test_scanner_resets_after_dismissal_retry_and_disappear(self):
        scanner = (IOS / "App" / "UI" / "ScannerViews.swift").read_text(encoding="utf-8")
        self.assertIn(".onDisappear { resetScanner() }", scanner)
        self.assertEqual(scanner.count("onDismiss: resetScanner"), 2)
        self.assertIn(".sheet(item: $receipt, onDismiss: resetScanner)", scanner)
        self.assertIn(".sheet(item: $admission, onDismiss: resetScanner)", scanner)
        self.assertIn('Button(L10n.string("common.retry", language: language)) { resetScanner() }', scanner)
        self.assertIn("private func resetScanner() {\n        scanned = false\n        message = \"\"\n    }", scanner)
        handle = scanner[scanner.index("    private func handle"):scanner.index("\n    }\n}", scanner.index("    private func handle"))]
        self.assertIn("guard !scanned", handle)
        invalid = handle[handle.index("guard let url = ReceiptLinkValidator"):]
        self.assertIn('scanned = true\n            message = L10n.string("scanner.invalid"', invalid)

    def test_hidden_form_dependencies_use_server_read_grants(self):
        models = (IOS / "Shared" / "NBModels.swift").read_text(encoding="utf-8")
        repository = (IOS / "App" / "ERPRepository.swift").read_text(encoding="utf-8")
        financial = (IOS / "App" / "UI" / "FinancialViews.swift").read_text(encoding="utf-8")
        students = (IOS / "App" / "UI" / "StudentsViews.swift").read_text(encoding="utf-8")
        records = (IOS / "App" / "UI" / "RecordViews.swift").read_text(encoding="utf-8")

        self.assertIn('return ["students", "admissions", "payments", "billing", "debtors"]', models)
        self.assertIn('case .courses:\n            return ["courses", "services", "students", "admissions", "payments", "billing", "enrollments"]', models)
        self.assertIn("public func canRead(as user: ERPUser) -> Bool", models)
        self.assertIn('if readPermissions.contains("__admin__") { return user.isAdmin }', models)
        self.assertIn("return user.permits(any: readPermissions)", models)

        visible_load = repository[:repository.index("    public func loadDependencies")]
        dependencies = repository[repository.index("    public func loadDependencies"):repository.index("    private func loadSection")]
        self.assertIn("section.isVisible(to: session.user)", visible_load)
        self.assertIn("section.canRead(as: user)", dependencies)
        self.assertNotIn("isVisible", dependencies)
        self.assertIn("await loadSection(section, force: force)", dependencies)

        payment_form = financial[financial.index("struct PaymentFormView"):financial.index("struct InvoiceListView")]
        invoice_form = financial[financial.index("struct InvoiceFormView"):]
        for form in (payment_form, invoice_form):
            with self.subTest(form=form.splitlines()[0]):
                self.assertIn(".task { await repository.loadDependencies([.students, .courses]) }", form)
                self.assertNotIn("await repository.load(.students)", form)
                self.assertNotIn("await repository.load(.courses)", form)
        admission_form = students[students.index("struct AdmissionFormView"):]
        self.assertIn("await repository.loadDependencies([.courses])", admission_form)
        self.assertIn("await repository.loadInstructorReferences()", admission_form)
        dynamic_form = records[records.index("struct DynamicRecordForm"):records.index("struct PermissionsEditor")]
        self.assertIn(".task { await repository.loadDependencies(referenceSections) }", dynamic_form)
        self.assertNotIn("await repository.load(reference)", dynamic_form)

    def test_custom_duration_is_free_typed_integer_with_server_range(self):
        metadata = (IOS / "Shared" / "NBFormMetadata.swift").read_text(encoding="utf-8")
        records = (IOS / "App" / "UI" / "RecordViews.swift").read_text(encoding="utf-8")

        self.assertEqual(len(re.findall(
            r'FormField\(key: "duration_days", kind: \.integer, required: true\)', metadata
        )), 2)
        integer_start = records.index("        case .integer:")
        integer_control = records[integer_start:records.index("        case .date:", integer_start)]
        self.assertIn("NativeTextField(title: title, text: textBinding(field.key), required: field.required, keyboard: .numberPad, capitalization: .never)",
                      integer_control)
        self.assertNotIn("Stepper", integer_control)
        self.assertNotIn("Picker(", integer_control)

        integer_validation = metadata[metadata.index("            case .integer:"):metadata.index("            case .student, .course:")]
        integer_validation = " ".join(integer_validation.split())
        self.assertIn("guard let numeric = value.doubleValue, numeric.isFinite, numeric.rounded() == numeric, let number = Int(exactly: numeric)",
                      integer_validation)
        self.assertIn('if field.key == "duration_days" { return !(1...3650).contains(number) }', integer_validation)

        invalid_ui = records[records.index("        guard invalidNumbers.isEmpty else {"):records.index("        saving = true")]
        self.assertRegex(invalid_ui,
                         r'if invalidField\?\.key == "duration_days" \{\s*validationKey = "validation\.duration"')
        self.assertIn('validationKey = "validation.reference"', invalid_ui)
        self.assertIn('validationKey = "validation.number"', invalid_ui)
        self.assertIn("L10n.string(validationKey, language: language)", invalid_ui)

    def test_enrollment_deposit_is_create_only_and_course_remains_editable(self):
        metadata = (IOS / "Shared" / "NBFormMetadata.swift").read_text(encoding="utf-8")
        records = (IOS / "App" / "UI" / "RecordViews.swift").read_text(encoding="utf-8")
        enrollment = metadata[metadata.index("    public static let enrollments"):metadata.index("    public static let notifications")]

        self.assertIn('FormField(key: "deposit", kind: .number, money: true)', enrollment)
        self.assertIn('], updateFieldKeys: ["course_id", "start_date", "end_date", "status", "fee", "discount"])', enrollment)
        self.assertNotIn('"student_id"', enrollment.split("updateFieldKeys:", 1)[1])
        self.assertNotIn('"deposit"', enrollment.split("updateFieldKeys:", 1)[1])
        self.assertIn('options: ["Active", "Completed", "Cancelled", "On Hold"]', enrollment)
        self.assertIn("let allowed = editing ? updateFieldKeys : createFieldKeys", metadata)
        self.assertIn("return fields.filter { !$0.readOnly && allowed.contains($0.key) }", metadata)
        self.assertIn("body = FormPayload.payload(fields: fields, values: values)", records)

    def test_course_catalogue_identity_selectors_and_tombstone_delete(self):
        metadata = (IOS / "Shared" / "NBFormMetadata.swift").read_text(encoding="utf-8")
        models = (IOS / "Shared" / "NBModels.swift").read_text(encoding="utf-8")
        records = (IOS / "App" / "UI" / "RecordViews.swift").read_text(encoding="utf-8")
        students = (IOS / "App" / "UI" / "StudentsViews.swift").read_text(encoding="utf-8")
        financials = (IOS / "App" / "UI" / "FinancialViews.swift").read_text(encoding="utf-8")

        course_metadata = metadata[metadata.index("    public static let courses"):metadata.index("    public static let services")]
        self.assertIn('FormField(key: "type"),', course_metadata)
        self.assertNotIn('"Custom"', course_metadata)
        self.assertIn('FormField(key: "duration_days", kind: .integer, required: true)', course_metadata)
        self.assertIn('case .courses: return ERPEndpoint(path: "/api/courses?include_deleted=1", responseKey: "courses")', models)

        policy = metadata[metadata.index("public enum CoursePackagePolicy"):metadata.index("public enum FormPayload")]
        self.assertIn('if let selectable = record["selectable"]?.boolValue { return selectable }', policy)
        self.assertIn('return record.bool("active") && !record.bool("deleted")', policy)
        self.assertIn("isSelectable(record) || id == selectedID", policy)
        self.assertIn('result["name"] = .string(selected.string("name"))', policy)
        self.assertIn('result["type"] = .string(selected.string("type"))', policy)
        self.assertIn('result["duration_days"] = .number(Double(duration))', policy)
        self.assertIn('result.removeValue(forKey: "name")', policy)
        self.assertIn('result.removeValue(forKey: "type")', policy)

        form = records[records.index("struct DynamicRecordForm"):records.index("struct PermissionsEditor")]
        self.assertIn("CoursePackagePolicy.selectableRecords(courseRecords)", form)
        self.assertIn("CoursePackagePolicy.selectedRecord(id: selectedCourseID, records: courseRecords)", form)
        self.assertIn("CoursePackagePolicy.createPayload(selected: selected, values: values)", form)
        self.assertIn("CoursePackagePolicy.updatePayload(record: record, values: values)", form)
        self.assertIn('LabeledContent(title, value: record?.string("name") ?? "")', form)
        self.assertIn('LabeledContent(title, value: record?.string("type") ?? values.string(field.key))', form)
        self.assertIn("CoursePackagePolicy.referenceRecords(allOptions, selectedID: current)", form)
        self.assertIn(".disabled(section == .courses && !CoursePackagePolicy.isSelectable(option))", form)
        self.assertIn(".disabled(section == .courses)", form)

        for source in (students, financials):
            with self.subTest(source=source.splitlines()[0]):
                self.assertIn("CoursePackagePolicy.referenceRecords(courses, selectedID: draft.courseID)", source)
                self.assertIn(".disabled(!CoursePackagePolicy.isSelectable(course))", source)
                self.assertIn(".disabled(true)", source)
        self.assertIn("selectableCourseIDs.contains(courseID)", students)
        self.assertIn("selectableCourseIDs.contains(draft.courseID)", financials)

        detail = records[records.index("struct RecordDetailView"):records.index("struct DynamicRecordForm")]
        self.assertIn('method: "DELETE", path: "/api/courses/\\(id)", body: [:]', detail)
        self.assertIn("Button(L10n.string(\"common.delete\", language: language), role: .destructive)", detail)
        self.assertIn('L10n.string("courses.delete_message", language: language)', detail)
        self.assertIn('!record.bool("deleted")', detail)
        self.assertIn(".onReceive(NotificationCenter.default.publisher(for: .erpDataChanged))", records)

    def test_active_native_strings_exist_in_english_and_nepali(self):
        localization = (IOS / "Shared" / "NBLocalization.swift").read_text(encoding="utf-8")
        metadata = (IOS / "Shared" / "NBFormMetadata.swift").read_text(encoding="utf-8")
        tables = {language: set(entries) for language, entries in swift_localization_tables(localization).items()}

        required = set(re.findall(r'\btitleKey:\s*"([^"]+)"', metadata))
        required.update(f"field.{key}" for key in re.findall(r'FormField\(key: "([^"]+)"', metadata))
        permissions = re.search(r'public static let permissionKeys = \[(.*?)\]', metadata, re.S)
        self.assertIsNotNone(permissions)
        required.update(f"permission.{key}" for key in re.findall(r'"([^"]+)"', permissions.group(1)))
        required.update(("field.duration_days", "validation.duration"))
        required.update((
            "settings.relay.title", "settings.relay.account", "settings.relay.not_connected",
            "settings.relay.client_id", "settings.relay.connect", "settings.relay.device_code",
            "settings.relay.open_verification", "settings.relay.device", "settings.relay.verified_revision",
            "settings.relay.sync", "settings.relay.reenroll", "settings.relay.rotate_ack_key",
            "settings.relay.disconnect", "settings.relay.enroll", "settings.relay.scope",
            "settings.relay.security", "settings.relay.message.connected",
            "settings.relay.message.connect_before_enroll", "settings.relay.message.enrolled",
            "settings.relay.message.ack_key_rotated", "settings.relay.message.disconnected",
            "settings.relay.message.rebaseline_required", "settings.relay.message.baseline_applied",
            "settings.relay.message.deltas_synchronized",
            "settings.relay.error.identity_changed_before_enrollment",
            "settings.relay.error.pending_journals_before_reenrollment",
            "settings.relay.error.admin_required", "settings.relay.error.pending_journals_before_disconnect",
            "settings.relay.error.identity_changed_before_sync", "settings.relay.error.https_required",
        ))

        for folder in ("App", "Shared"):
            for path in sorted((IOS / folder).rglob("*.swift")):
                source = path.read_text(encoding="utf-8")
                references = re.findall(r'\b(?:L10n\.string|LocalizedText)\(\s*"([^"]+)"', source)
                required.update(key for key in references if r"\(" not in key)

        self.assertTrue(required)
        for language, keys in tables.items():
            with self.subTest(language=language):
                self.assertEqual(sorted(required - keys), [])

    def test_onedrive_relay_settings_and_messages_are_bilingual(self):
        settings = (IOS / "App" / "UI" / "SettingsView.swift").read_text(encoding="utf-8")
        localization = (IOS / "Shared" / "NBLocalization.swift").read_text(encoding="utf-8")
        controller = (IOS / "App" / "Networking" / "OneDriveRelayController.swift").read_text(encoding="utf-8")
        tables = swift_localization_tables(localization)

        nepali_labels = {
            "settings.relay.title": "OneDrive रिले",
            "settings.relay.account": "OneDrive खाता",
            "settings.relay.not_connected": "जडान भएको छैन",
            "settings.relay.client_id": "Microsoft सार्वजनिक क्लाइन्ट ID (GUID)",
            "settings.relay.connect": "OneDrive जडान गर्नुहोस्",
            "settings.relay.device_code": "उपकरण कोड",
            "settings.relay.open_verification": "Microsoft प्रमाणीकरण खोल्नुहोस्",
            "settings.relay.device": "रिले उपकरण",
            "settings.relay.verified_revision": "प्रमाणित संशोधन",
            "settings.relay.sync": "प्रमाणित रिले डेटा सिङ्क गर्नुहोस्",
            "settings.relay.reenroll": "उपकरण नामांकन / पुनः नामांकन",
            "settings.relay.rotate_ack_key": "ACK प्रमाणीकरण कुञ्जी परिवर्तन गर्नुहोस्",
            "settings.relay.disconnect": "OneDrive रिले जडान विच्छेदन गर्नुहोस्",
            "settings.relay.enroll": "ERP प्रयोगकर्तासँग उपकरण नामांकन गर्नुहोस्",
            "settings.relay.scope": "रिले मार्फत v1 विद्यार्थी, नामांकन, भुक्तानी र बिल सिर्जना मात्र हुन्छन्। अन्य नेटिभ परिवर्तनहरू अघिको प्रत्यक्ष API मार्ग नै प्रयोग गर्छन्।",
            "settings.relay.security": "OAuth टोकन र अलग अपलोड/ACK गोप्य कुञ्जीहरू केवल उपकरणमा रहेको Keychain मा सुरक्षित हुन्छन्। रिले सिङ्कले हस्ताक्षर गरिएको अपरिवर्तनीय जर्नल र प्रमाणित बेसलाइन/डेल्टा प्रयोग गर्छ।",
        }
        for key, nepali in nepali_labels.items():
            with self.subTest(key=key):
                self.assertIn(f'L10n.string("{key}", language: language)', settings)
                self.assertEqual(tables["nepali"][key], nepali)
                self.assertNotEqual(tables["english"][key], nepali)

        english_values = set(tables["english"].values())
        for message in re.findall(r'message = "([^"\\]+)"', controller):
            with self.subTest(controller_message=message):
                self.assertIn(f'case "{message}":', settings)
                self.assertIn(message, english_values)
        for message in re.findall(r'RelayError\.\w+\("([^"]+)"', controller):
            with self.subTest(controller_error=message):
                self.assertIn(f'case "{message}":', settings)
                self.assertIn(message, english_values)

        self.assertIn("Text(verbatim: localizedRelayMessage(relay.message))", settings)
        self.assertNotIn("Text(relay.message)", settings)
        self.assertIn('let baselinePrefix = "Verified baseline "', settings)
        self.assertIn('let deltaSuffix = " ordered delta(s) synchronized."', settings)
        self.assertIn('let synchronizedPrefix = "Synchronized "', settings)
        self.assertIn('let synchronizedSuffix = " ordered delta(s)."', settings)
        self.assertIn('parameters: ["baseline": baseline, "deltas": deltas]', settings)
        self.assertIn('parameters: ["deltas": deltas]', settings)
        self.assertIn("value = value.replacingOccurrences(of: \"{\\(name)}\", with: replacement)", localization)

        for key, value in tables["english"].items():
            if key.startswith("settings.relay."):
                with self.subTest(relay_key=key):
                    self.assertIn(key, tables["nepali"])
                    self.assertRegex(tables["nepali"][key], r"[\u0900-\u097f]")

        legacy_controls = (
            'LabeledContent("OneDrive"', 'TextField("Microsoft public client ID (GUID)"',
            'Button("Connect OneDrive"', 'LabeledContent("Device code"',
            'Link("Open Microsoft verification"', 'LabeledContent("Relay device"',
            'LabeledContent("Verified revision"', 'Button("Sync verified relay data"',
            'Button("Enroll / Re-enroll Device"', 'Button("Rotate ACK Verification Key"',
            'Button("Disconnect OneDrive Relay"', 'Button("Enroll Device with ERP User"',
            'Text("Only v1 student', 'Label("OneDrive Relay"', 'Text("OAuth tokens and separate upload/ACK secrets',
        )
        for literal in legacy_controls:
            with self.subTest(legacy_control=literal):
                self.assertNotIn(literal, settings)

    def test_app_title_alias_is_bilingual_without_changing_app_name(self):
        localization = (IOS / "Shared" / "NBLocalization.swift").read_text(encoding="utf-8")
        tables = swift_localization_tables(localization)

        self.assertEqual(tables["english"]["app_title"], "Official Management Software")
        self.assertEqual(tables["nepali"]["app_title"], "आधिकारिक व्यवस्थापन सफ्टवेयर")
        self.assertEqual(tables["english"]["app.name"], "Namaste Buddha")
        self.assertEqual(tables["nepali"]["app.name"], "नमस्ते बुद्ध")

    def test_admission_instructor_picker_uses_minimal_reference_endpoint(self):
        client = (IOS / "App" / "Networking" / "SecureAPIClient.swift").read_text(encoding="utf-8")
        repository = (IOS / "App" / "ERPRepository.swift").read_text(encoding="utf-8")
        students = (IOS / "App" / "UI" / "StudentsViews.swift").read_text(encoding="utf-8")

        self.assertIn("public struct InstructorReference: Decodable, Sendable", client)
        self.assertIn("let instructors: [InstructorReference]", client)
        self.assertIn('path: "/api/references/instructors"', client)
        self.assertIn("return response.instructors", client)
        self.assertIn('"id": .number(Double(id)), "name": .string(name)', client)

        loader_start = repository.index("    public func loadInstructorReferences(")
        loader = repository[loader_start:repository.index("    private func loadSection", loader_start)]
        self.assertIn(
            'session.user.permits(any: ["students", "admissions", "enrollments", "schedule", "attendance", "instructors"])',
            loader,
        )
        self.assertIn("client.instructorReferences(origin: session.origin, token: session.token)", loader)
        self.assertIn("sessionManager.session?.fence == fence", loader)
        self.assertIn(r"instructorReferences = references.map(\.jsonValue)", loader)
        self.assertNotIn("ERPSection.instructors.canRead", loader)

        self.assertIn("@Published public private(set) var instructorReferences: [JSONValue] = []", repository)
        reset = repository[repository.index("    public func resetForIdentityChange"):repository.index("    public func loadStudentFinancials")]
        self.assertIn("instructorReferences = []", reset)
        self.assertIn("instructorReferencesLoaded = false", reset)
        self.assertIn("loadingInstructorReferenceFence = nil", reset)

        self.assertIn("repository.instructorReferences", students)
        self.assertNotIn("repository.rows(.instructors)", students)
        self.assertNotIn("loadDependencies([.instructors])", students)
        detail = students[students.index("struct StudentDetailView"):students.index("struct AdmissionDraft")]
        self.assertIn("await repository.loadInstructorReferences()", detail)
        admission_form = students[students.index("struct AdmissionFormView"):]
        self.assertIn("await repository.loadDependencies([.courses])", admission_form)
        self.assertIn("await repository.loadInstructorReferences()", admission_form)
        self.assertIn('instructorID = max(0, student.int("instructor_id"))', students)
        self.assertIn(
            'if draft.instructorID > 0 && !instructors.contains(where: { $0.int("id") == draft.instructorID })',
            admission_form,
        )
        self.assertIn(r'Text("ID #\(draft.instructorID)").tag(draft.instructorID)', admission_form)

    def test_admission_payload_preserves_instructor_notes_and_date_semantics(self):
        students = (IOS / "App" / "UI" / "StudentsViews.swift").read_text(encoding="utf-8")
        draft = students[students.index("struct AdmissionDraft"):students.index("struct AdmissionFormView")]
        payload = draft[draft.index("    func payload(editing: Bool, selectableCourseIDs:"):]
        edit_start = payload.index("        if editing {")
        create_start = payload.index("        } else if instructorID > 0 {", edit_start)
        photo_start = payload.index("        if !photoBase64.isEmpty", create_start)
        edit_branch = payload[edit_start:create_start]
        create_branch = payload[create_start:photo_start]

        package_patch_start = payload.index("        // Keep an unchanged historical package label")
        self.assertIn('if !editing || courseID > 0 || packageName != student?.string("package_name") {', payload)
        self.assertIn('body["package_name"] = .string(packageName)', payload[package_patch_start:edit_start])
        self.assertNotIn('body["instructor_id"]', payload[:edit_start])
        self.assertIn('body["instructor_id"] = .number(Double(max(0, instructorID)))', edit_branch)
        self.assertIn('body["instructor_id"] = .number(Double(instructorID))', create_branch)
        self.assertIn("static let notesMaxLength = 2000", draft)
        self.assertIn("String(text.unicodeScalars.prefix(notesMaxLength))", draft)
        self.assertIn('notes = Self.boundedNotes(student.string("notes"))', draft)
        self.assertIn('"notes": .string(Self.boundedNotes(notes))', payload)
        self.assertIn(
            'admissionDate = student.string("admission_date").isEmpty ? NBDate.string(Date()) : student.string("admission_date")',
            draft,
        )
        self.assertIn('"admission_date": .string(admissionDate)', payload)
        form = students[students.index("struct AdmissionFormView"):]
        self.assertIn("draft.notes = AdmissionDraft.boundedNotes(value)", form)
        self.assertIn('NativeDateField(title: L10n.string("students.admission_date", language: language), text: $draft.admissionDate)', form)

    def test_financial_totals_cap_advances_and_preserve_invoice_create_semantics(self):
        financials = (IOS / "Shared" / "NBFinancials.swift").read_text(encoding="utf-8")
        financial_views = (IOS / "App" / "UI" / "FinancialViews.swift").read_text(encoding="utf-8")
        students = (IOS / "App" / "UI" / "StudentsViews.swift").read_text(encoding="utf-8")

        def calculation(name: str, following: str) -> str:
            start = financials.index(f"    public static func {name}(")
            end = financials.index(f"    public static func {following}(", start)
            return " ".join(financials[start:end].split())

        admission = calculation("admission", "invoice")
        self.assertIn("let safeDiscount = rounded(min(max(0, discount), safeAmount))", admission)
        self.assertIn("let final = max(0, safeAmount - safeDiscount)", admission)
        self.assertIn("let paid = min(safeAdvance, final)", admission)
        self.assertIn("due: rounded(final - paid)", admission)

        invoice = calculation("invoice", "projectedPayment")
        self.assertIn("let safeDiscount = rounded(min(max(0, discount), safeAmount + safeAdditional))", invoice)
        self.assertIn("let final = max(0, safeAmount + safeAdditional - safeDiscount)", invoice)
        self.assertIn("let safePaid = min(max(0, max(rounded(advance), rounded(paid))), final)", invoice)
        self.assertIn("due: rounded(final - safePaid), credit: 0", invoice)

        payment = calculation("projectedPayment", "rounded")
        self.assertIn("let paid = min(safeAmount, safeBalance)", payment)
        self.assertIn("due: rounded(safeBalance - paid), credit: rounded(max(0, safeAmount - safeBalance))", payment)
        self.assertIn("NBFinancials.projectedPayment(balance: balance, amount: NBFinancials.decimal(draft.amount))",
                      financial_views)

        invoice_draft = financial_views[financial_views.index("struct InvoiceDraft"):financial_views.index("struct InvoiceFormView")]
        invoice_payload = invoice_draft[invoice_draft.index("    func payload(editing: Bool)"):]
        edit_branch = invoice_payload[invoice_payload.index("        if editing {"):invoice_payload.index("        } else {")]
        create_branch = invoice_payload[invoice_payload.index("        } else {"):]
        self.assertIn('body["status"] = .string(status)', edit_branch)
        self.assertNotIn('body["advance_amount"]', edit_branch)
        self.assertNotIn('body["paid"]', edit_branch)
        self.assertIn('body["advance_amount"] = NBFinancials.jsonNumber(figures.paid)', create_branch)
        self.assertIn('body["paid"] = NBFinancials.jsonNumber(figures.paid)', create_branch)

        admission_draft = students[students.index("struct AdmissionDraft"):students.index("struct AdmissionFormView")]
        admission_payload = admission_draft[admission_draft.index("    func payload(editing: Bool, selectableCourseIDs:"):]
        self.assertIn('"final_amount": NBFinancials.jsonNumber(figures.final)', admission_payload)
        self.assertIn('"advance_amount": NBFinancials.jsonNumber(figures.paid)', admission_payload)


if __name__ == "__main__":
    unittest.main(verbosity=2)
