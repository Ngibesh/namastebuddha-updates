import Foundation
import XCTest
@testable import NBProtocol

// Derived from onedrive_relay.py and checked by ops/test_ios_relay_wire.py.
private let goldenCanonical = #"{"a":{"flag":true,"unicode":"Nepal"},"float":1e-07,"large":9007199254740993,"z":1,"zero":-0.0}"#
private let goldenContentID = "sha256:a58fd1739422b7ab353fa4bfa70721c57e1820f174d8a96fef3ce7c6342556ce"
private let goldenEnvelopeSignedJSON = #"{"device_id":"device-1","expires_at":1800003600,"issued_at":1799999940,"key_id":"key-1","permissions":[{"entity":"billing","operation":"create"},{"entity":"enrollment","operation":"create"},{"entity":"payment","operation":"create"},{"entity":"student","operation":"create"}],"revocation_version":0,"revoked":false,"schema_version":1,"user_id":"erp-user-1"}"#
private let goldenEnvelopeSignature = "a003512d480e1ed60117ccb960b3d88e39a957fafa8525cefca817c8fae4fb98"
private let goldenEnvelopeContentID = "sha256:8d496e2efc5e0c646d781d2454e5a3a5f37b40082d1ce6ffb137cf4bfab935a8"
private let goldenEntryPayloadID = "sha256:fa2b84b856710a6ad481c131fdc912ed8a102f879b8a8c49a638104e39429523"
private let goldenEntryRequestID = "sha256:818cf9b956e53878667edf8917dc60bd9c8cbc452ab55a71e530ef2744060c2a"
private let goldenJournalSignedJSON = #"{"created_at":"2027-01-15T07:59:59Z","device_id":"device-1","entries_digest":"sha256:2b33b27abb28e65ef411a0ff69b57220797bda50176e64ab3177f4c745d7fb59","envelope_id":"sha256:8d496e2efc5e0c646d781d2454e5a3a5f37b40082d1ce6ffb137cf4bfab935a8","journal_id":"journal-1","schema_version":1,"sequence":1}"#
private let goldenJournalSignature = "6c14dee13b8e9af752f397c954e85bf0d72c2344b4ddaef13641745a030c79c2"
private let goldenJournalContentID = "sha256:72f1419773c04c7c95eb4e215185f7b550b38edfa6bd43936a1010b2455d9e17"
private let goldenACKSignedJSON = #"{"device_id":"device-1","entry_id":"entry-1","journal_id":"journal-1","reason_code":null,"reason_detail":null,"request_id":"sha256:818cf9b956e53878667edf8917dc60bd9c8cbc452ab55a71e530ef2744060c2a","result_reference":"student:1","schema_version":1,"sequence":1,"server_entry_id":"sha256:818cf9b956e53878667edf8917dc60bd9c8cbc452ab55a71e530ef2744060c2a","status":"applied","timestamp":"2027-01-15T08:00:00Z"}"#
private let goldenACKSignature = "43788afd12d2ef2fe613e760bc813d2e046b89b18ccc10e3184d47d6d6958cea"
private let goldenDeviceACKSignature = "5e9e59f41a5391b29550f76e38f3887a75518604340341a4305aed1744710709"
private let goldenDeltaSignedJSON = #"{"ack_key_id":"ack-key-1","baseline":false,"baseline_complete":false,"changes":[{"entity":"payment","entity_id":7,"operation":"update","revision":1,"row":{"amount":"10.00","id":7,"note":"Nepal"}}],"device_id":"device-1","expires_at":1800003600,"from_revision":0,"issued_at":1799999940,"schema_version":1,"timestamp":"2027-01-15T08:00:00Z","to_revision":1,"user_id":"erp-user-1"}"#
private let goldenDeltaSignature = "640405fda75f332567c8d7175299a11f1e4ce0800c4a105e0c58d675dbbe5120"
private let goldenDeltaContentID = "sha256:2e34c4c9624b1d598a44c85390896b23f18fcf562ef6fbb193e2a55453be3676"

final class NBRelayWireTests: XCTestCase {
    private let now: Int64 = 1_800_000_000
    private var deviceSecret: Data { Data("fake-device-secret-for-relay-tests-only-32".utf8) }
    private var serverSecret: Data { Data("fake-server-ack-secret-for-relay-tests-only-32".utf8) }

    private func makePermissions() throws -> [EntityPermission] {
        try ["student", "enrollment", "payment", "billing"].map {
            try EntityPermission(entity: $0, operation: "create")
        }
    }

    private func makeEnvelope() throws -> DeviceEnvelope {
        try DeviceEnvelope(
            deviceID: "device-1", userID: "erp-user-1",
            issuedAt: now - 60, expiresAt: now + 3600, keyID: "key-1",
            permissions: makePermissions(), revoked: false, revocationVersion: 0
        ).signed(with: deviceSecret)
    }

    private func makeEntry() throws -> JournalEntry {
        try JournalEntry(
            entryID: "entry-1", entity: "payment", operation: "create",
            payload: [
                "student_id": .int(1), "amount": .string("1000.00"),
                "date": .string("2026-11-17"), "method": .string("Cash"),
            ],
            idempotencyKey: "idem-1"
        )
    }

    private func makeJournal(_ envelope: DeviceEnvelope) throws -> Journal {
        let journal = try Journal.build(
            envelope: envelope, journalID: "journal-1", sequence: 1,
            createdAt: "2027-01-15T07:59:59Z", entries: [makeEntry()]
        )
        return try journal.signed(with: deviceSecret)
    }

    private func makeDelta() throws -> DeviceDeltaBatch {
        let change = try RelayDeltaChange(
            revision: 1, entity: "payment", entityID: 7, operation: "update",
            row: ["id": .int(7), "amount": .string("10.00"), "note": .string("Nepal")]
        )
        return try DeviceDeltaBatch(
            deviceID: "device-1", userID: "erp-user-1", ackKeyID: "ack-key-1",
            issuedAt: now - 60, expiresAt: now + 3600,
            baseline: false, baselineComplete: false,
            fromRevision: 0, toRevision: 1, changes: [change],
            timestamp: "2027-01-15T08:00:00Z"
        ).signed(with: deviceSecret)
    }

    func testCanonicalGoldenVectorPreservesIntegerPrecisionAndFloatSpelling() throws {
        let value = RelayJSON.object([
            "z": .int(1),
            "a": .object(["unicode": .string("Nepal"), "flag": .bool(true)]),
            "large": .integer("9007199254740993"),
            "float": .number(1e-7),
            "zero": .number(-0.0),
        ])
        XCTAssertEqual(try value.canonicalString(), goldenCanonical)
        XCTAssertEqual(try RelayWire.contentID(value), goldenContentID)
        let parsed = try RelayJSON.parse(#"{"n":9007199254740993,"f":1e-7}"#)
        XCTAssertEqual(try parsed.canonicalString(), #"{"f":1e-07,"n":9007199254740993}"#)
    }

    func testStrictParserRejectsDuplicateKeysNonfiniteInvalidUTF8AndDepth() throws {
        for raw in [#"{"x":1,"x":2}"#, #"{"x":NaN}"#, #"{"x":1e999}"#] {
            XCTAssertThrowsError(try RelayJSON.parse(raw))
        }
        XCTAssertThrowsError(try RelayJSON.parse(Data([0xFF])))
        XCTAssertThrowsError(try RelayJSON.parse("{" + String(repeating: "x", count: 100) + "}", maxBytes: 10))
        var nested = RelayJSON.string("leaf")
        for _ in 0..<(RelayWire.maxJSONDepth + 2) { nested = .object(["nested": nested]) }
        XCTAssertThrowsError(try nested.canonicalData())
    }

    func testGoldenEnvelopeAndJournalSignaturesAndContentIDs() throws {
        XCTAssertEqual(RelayWire.envelopeDomain, Data("onedrive-relay/envelope/v1\0".utf8))
        XCTAssertEqual(RelayWire.journalDomain, Data("onedrive-relay/journal/v1\0".utf8))
        let envelope = try makeEnvelope()
        XCTAssertEqual(try envelope.signedJSON.canonicalString(), goldenEnvelopeSignedJSON)
        XCTAssertEqual(envelope.signature, goldenEnvelopeSignature)
        XCTAssertEqual(try envelope.contentID, goldenEnvelopeContentID)
        try envelope.verifySignature(with: deviceSecret)
        try envelope.verify(
            with: deviceSecret,
            revocation: try RevocationState(revoked: false, revocationVersion: 0),
            now: now
        )
        let entry = try makeEntry()
        XCTAssertEqual(try entry.payloadID, goldenEntryPayloadID)
        XCTAssertEqual(try entry.requestID, goldenEntryRequestID)
        let journal = try makeJournal(envelope)
        XCTAssertEqual(journal.entriesDigest, "sha256:2b33b27abb28e65ef411a0ff69b57220797bda50176e64ab3177f4c745d7fb59")
        XCTAssertEqual(try journal.signedJSON.canonicalString(), goldenJournalSignedJSON)
        XCTAssertEqual(journal.signature, goldenJournalSignature)
        XCTAssertEqual(try journal.contentID, goldenJournalContentID)
        try journal.verify(envelope: envelope, secret: deviceSecret)
        XCTAssertThrowsError(try envelope.verifySignature(with: Data(repeating: 1, count: 32)))
    }

    func testGoldenLegacyAndDeviceAcknowledgementSignatures() throws {
        XCTAssertEqual(RelayWire.acknowledgementDomain, Data("onedrive-relay/acknowledgement/v1\0".utf8))
        let requestID = try makeEntry().requestID
        let legacy = try Acknowledgement(
            deviceID: "device-1", journalID: "journal-1", sequence: 1,
            entryID: "entry-1", serverEntryID: requestID, status: "applied",
            timestamp: "2027-01-15T08:00:00Z", resultReference: "student:1",
            requestID: requestID
        ).signed(with: serverSecret)
        XCTAssertEqual(try legacy.signedJSON.canonicalString(), goldenACKSignedJSON)
        XCTAssertEqual(legacy.signature, goldenACKSignature)
        try legacy.verify(serverSecret: serverSecret)
        XCTAssertThrowsError(try legacy.verifyDevice(secret: serverSecret)) { error in
            XCTAssertEqual((error as? RelayError)?.code, "ack_key_missing")
        }
        let deviceACK = try Acknowledgement(
            deviceID: "device-1", journalID: "journal-1", sequence: 1,
            entryID: "entry-1", serverEntryID: requestID, status: "applied",
            timestamp: "2027-01-15T08:00:00Z", resultReference: "student:1",
            requestID: requestID, ackKeyID: "ack-key-1"
        ).signed(with: serverSecret)
        XCTAssertEqual(deviceACK.signature, goldenDeviceACKSignature)
        try deviceACK.verifyDevice(
            secret: serverSecret, deviceID: "device-1", ackKeyID: "ack-key-1", expiresAt: now + 3600
        )
        XCTAssertThrowsError(try deviceACK.verifyDevice(
            secret: serverSecret, deviceID: "device-2", ackKeyID: "ack-key-1"
        )) { error in
            XCTAssertEqual((error as? RelayError)?.code, "ack_device_binding_mismatch")
        }
        XCTAssertThrowsError(try deviceACK.verifyDevice(
            secret: serverSecret, ackKeyID: "ack-key-1", expiresAt: now
        )) { error in
            XCTAssertEqual((error as? RelayError)?.code, "ack_key_expired")
        }
    }

    func testGoldenDeltaSignatureBindingAndCursorValidation() throws {
        XCTAssertEqual(RelayWire.deltaDomain, Data("onedrive-relay/delta/v1\0".utf8))
        let delta = try makeDelta()
        XCTAssertEqual(try delta.signedJSON.canonicalString(), goldenDeltaSignedJSON)
        XCTAssertEqual(delta.signature, goldenDeltaSignature)
        XCTAssertEqual(try delta.contentID, goldenDeltaContentID)
        try delta.verify(
            secret: deviceSecret, deviceID: "device-1", userID: "erp-user-1",
            ackKeyID: "ack-key-1", expiresAt: now + 3600
        )
        XCTAssertThrowsError(try delta.verify(
            secret: deviceSecret, ackKeyID: "ack-key-1", expiresAt: now
        )) { error in
            XCTAssertEqual((error as? RelayError)?.code, "delta_key_expired")
        }
        let snapshot = try RelayDeltaChange(
            revision: nil, entity: "student", entityID: 9, operation: "snapshot",
            row: ["id": .int(9), "name": .string("Snapshot")]
        )
        let baseline = try DeviceDeltaBatch(
            deviceID: "device-1", userID: "1", ackKeyID: "ack-key-1",
            issuedAt: now - 60, expiresAt: now + 3600,
            baseline: true, baselineComplete: false,
            fromRevision: 0, toRevision: 0, changes: [snapshot],
            timestamp: "2027-01-15T08:00:00Z"
        )
        XCTAssertEqual(baseline.userID, "1")
        XCTAssertThrowsError(try DeviceDeltaBatch(
            deviceID: "device-1", userID: "1", ackKeyID: "ack-key-1",
            issuedAt: now - 60, expiresAt: now + 3600,
            baseline: false, baselineComplete: false,
            fromRevision: 0, toRevision: 1, changes: [snapshot],
            timestamp: "2027-01-15T08:00:00Z"
        ))
        let tombstone = try RelayDeltaChange(
            revision: 2, entity: "student", entityID: 9, operation: "delete"
        )
        XCTAssertThrowsError(try DeviceDeltaBatch(
            deviceID: "device-1", userID: "1", ackKeyID: "ack-key-1",
            issuedAt: now - 60, expiresAt: now + 3600,
            baseline: false, baselineComplete: false,
            fromRevision: 0, toRevision: 1, changes: [tombstone],
            timestamp: "2027-01-15T08:00:00Z"
        ))
    }

    func testAllCreatePayloadSchemasAndBounds() throws {
        let payloads: [String: [String: RelayJSON]] = [
            "student": [
                "admission_no": .string("ADM-001"), "name": .string("Test Student"),
                "admission_date": .string("2026-11-17"), "phone": .string("9800000000"),
            ],
            "enrollment": [
                "student_id": .int(1), "course_id": .int(2),
                "start_date": .string("2026-11-18"), "fee": .string("10000.00"),
            ],
            "payment": [
                "student_id": .int(1), "amount": .string("1000.00"),
                "date": .string("2026-11-17"), "method": .string("Cash"),
            ],
            "billing": [
                "invoice_no": .string("INV-001"), "student_id": .int(1),
                "amount": .string("10000.00"), "date": .string("2026-11-17"),
                "tax": .string("130.00"),
            ],
        ]
        for (entity, payload) in payloads {
            XCTAssertEqual(try RelayPayloads.validate(entity: entity, payload: payload), payload)
        }
        var payment = payloads["payment"]!
        payment["amount"] = .string("999999999999.99")
        _ = try RelayPayloads.validate(entity: "payment", payload: payment)
        for amount in ["0.00", "-1.00", "1e3", "1000000000000.00"] {
            payment["amount"] = .string(amount)
            XCTAssertThrowsError(try RelayPayloads.validate(entity: "payment", payload: payment))
        }
        payment["amount"] = .string("1.00")
        payment["sql"] = .string("DROP TABLE payments")
        XCTAssertThrowsError(try RelayPayloads.validate(entity: "payment", payload: payment))
        var student = payloads["student"]!
        student["name"] = .string(String(repeating: "x", count: 201))
        XCTAssertThrowsError(try RelayPayloads.validate(entity: "student", payload: student))
        student["name"] = .string("Student")
        student["admission_date"] = .string("2026-02-30")
        XCTAssertThrowsError(try RelayPayloads.validate(entity: "student", payload: student))
        XCTAssertThrowsError(try JournalEntry(
            entryID: "entry-1", entity: "student", operation: "update",
            payload: student, idempotencyKey: "idem-1"
        )) { error in
            XCTAssertEqual((error as? RelayError)?.code, "operation_not_allowed")
        }
    }

    func testModelsRejectUnknownFieldsDuplicatePermissionsAndDigestTampering() throws {
        let envelope = try makeEnvelope()
        var raw = envelope.json.objectValue!
        raw["unknown"] = .int(1)
        XCTAssertThrowsError(try DeviceEnvelope(json: .object(raw)))
        raw = envelope.json.objectValue!
        raw["user_id"] = .int(7)
        let normalized = try DeviceEnvelope(json: .object(raw))
        XCTAssertEqual(normalized.userID, "7")
        raw = envelope.json.objectValue!
        raw["permissions"] = .array([
            .object(["entity": .string("student"), "operation": .string("create")]),
            .object(["entity": .string("student"), "operation": .string("create")]),
        ])
        XCTAssertThrowsError(try DeviceEnvelope(json: .object(raw)))

        let journal = try makeJournal(envelope)
        raw = journal.json.objectValue!
        var entries = raw["entries"]!.arrayValue!
        var entry = entries[0].objectValue!
        var payload = entry["payload"]!.objectValue!
        payload["amount"] = .string("2000.00")
        entry["payload"] = .object(payload)
        entries[0] = .object(entry)
        raw["entries"] = .array(entries)
        XCTAssertThrowsError(try Journal(json: .object(raw))) { error in
            XCTAssertEqual((error as? RelayError)?.code, "entries_digest_mismatch")
        }
    }
}
