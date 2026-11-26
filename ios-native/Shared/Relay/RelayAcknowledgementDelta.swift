import Foundation

public struct Acknowledgement: Equatable, Sendable {
    public let schemaVersion: Int
    public let deviceID: String
    public let journalID: String
    public let sequence: Int64
    public let entryID: String
    public let serverEntryID: String
    public let status: String
    public let timestamp: String
    public let resultReference: String
    public let requestID: String
    public let reasonCode: String?
    public let reasonDetail: String?
    public let signature: String
    public let ackKeyID: String?

    public init(
        schemaVersion: Int = RelayWire.schemaVersion,
        deviceID: String,
        journalID: String,
        sequence: Int64,
        entryID: String,
        serverEntryID: String,
        status: String,
        timestamp: String,
        resultReference: String,
        requestID: String,
        reasonCode: String? = nil,
        reasonDetail: String? = nil,
        signature: String = "",
        ackKeyID: String? = nil
    ) throws {
        guard schemaVersion == RelayWire.schemaVersion else {
            throw RelayError.validation("schema_version must equal the supported schema version")
        }
        self.schemaVersion = schemaVersion
        self.deviceID = try RelayValidation.identifierValue(deviceID, "device_id")
        self.journalID = try RelayValidation.identifierValue(journalID, "journal_id")
        self.sequence = try RelayValidation.integerValue(
            sequence, "sequence", minimum: 1, maximum: RelayWire.maxInt64
        )
        self.entryID = try RelayValidation.identifierValue(entryID, "entry_id")
        self.serverEntryID = try RelayValidation.hashValue(serverEntryID, "server_entry_id")
        guard RelayWire.acknowledgementStatuses.contains(status) else {
            throw RelayError.validation("unknown acknowledgement status")
        }
        self.status = status
        self.timestamp = try RelayValidation.timestampValue(timestamp, "timestamp")
        self.resultReference = try RelayValidation.textValue(resultReference, "result_reference")
        self.requestID = try RelayValidation.hashValue(requestID, "request_id")
        if let reasonCode {
            self.reasonCode = try RelayValidation.identifierValue(reasonCode, "reason_code")
        } else {
            self.reasonCode = nil
        }
        if let reasonDetail {
            self.reasonDetail = try RelayValidation.textValue(
                reasonDetail, "reason_detail", maximum: 512
            )
        } else {
            self.reasonDetail = nil
        }
        self.signature = try RelayValidation.signatureValue(signature)
        if let ackKeyID {
            self.ackKeyID = try RelayValidation.identifierValue(ackKeyID, "ack_key_id")
        } else {
            self.ackKeyID = nil
        }
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "acknowledgement", maxBytes: RelayWire.maxEnvelopeBytes)
        let required: Set<String> = [
            "schema_version", "device_id", "journal_id", "sequence", "entry_id",
            "server_entry_id", "status", "timestamp", "result_reference", "request_id",
        ]
        try RelayValidation.fields(
            object, required: required,
            optional: ["reason_code", "reason_detail", "signature", "ack_key_id"]
        )
        guard case .integer(let schemaToken) = object["schema_version"]!,
              schemaToken == String(RelayWire.schemaVersion) else {
            throw RelayError.validation("schema_version must be an integer equal to the supported version")
        }
        let reasonCode: String?
        if let raw = object["reason_code"], raw != .null {
            reasonCode = try RelayValidation.identifier(raw, "reason_code")
        } else {
            reasonCode = nil
        }
        let reasonDetail: String?
        if let raw = object["reason_detail"], raw != .null {
            reasonDetail = try RelayValidation.text(raw, "reason_detail", maximum: 512)
        } else {
            reasonDetail = nil
        }
        let ackKeyID: String?
        if let raw = object["ack_key_id"], raw != .null {
            ackKeyID = try RelayValidation.identifier(raw, "ack_key_id")
        } else {
            ackKeyID = nil
        }
        let signature: String
        if let raw = object["signature"] {
            signature = try RelayValidation.signature(raw)
        } else {
            signature = ""
        }
        try self.init(
            schemaVersion: RelayWire.schemaVersion,
            deviceID: RelayValidation.identifier(object["device_id"]!, "device_id"),
            journalID: RelayValidation.identifier(object["journal_id"]!, "journal_id"),
            sequence: RelayValidation.integer(
                object["sequence"]!, "sequence", minimum: 1, maximum: RelayWire.maxInt64
            ),
            entryID: RelayValidation.identifier(object["entry_id"]!, "entry_id"),
            serverEntryID: RelayValidation.hash(object["server_entry_id"]!, "server_entry_id"),
            status: RelayValidation.identifier(object["status"]!, "status"),
            timestamp: RelayValidation.timestamp(object["timestamp"]!, "timestamp"),
            resultReference: RelayValidation.text(object["result_reference"]!, "result_reference"),
            requestID: RelayValidation.hash(object["request_id"]!, "request_id"),
            reasonCode: reasonCode,
            reasonDetail: reasonDetail,
            signature: signature,
            ackKeyID: ackKeyID
        )
    }

    public var signedJSON: RelayJSON {
        var object: [String: RelayJSON] = [
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "journal_id": .string(journalID),
            "sequence": .int64(sequence),
            "entry_id": .string(entryID),
            "server_entry_id": .string(serverEntryID),
            "status": .string(status),
            "timestamp": .string(timestamp),
            "result_reference": .string(resultReference),
            "request_id": .string(requestID),
            // Legacy ACK signatures include these null members explicitly.
            "reason_code": reasonCode.map(RelayJSON.string) ?? .null,
            "reason_detail": reasonDetail.map(RelayJSON.string) ?? .null,
        ]
        if let ackKeyID { object["ack_key_id"] = .string(ackKeyID) }
        return .object(object)
    }

    public var json: RelayJSON {
        var object: [String: RelayJSON] = [
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "journal_id": .string(journalID),
            "sequence": .int64(sequence),
            "entry_id": .string(entryID),
            "server_entry_id": .string(serverEntryID),
            "status": .string(status),
            "timestamp": .string(timestamp),
            "result_reference": .string(resultReference),
            "request_id": .string(requestID),
            "reason_code": reasonCode.map(RelayJSON.string) ?? .null,
            "reason_detail": reasonDetail.map(RelayJSON.string) ?? .null,
            "signature": .string(signature),
        ]
        if let ackKeyID { object["ack_key_id"] = .string(ackKeyID) }
        return .object(object)
    }

    public func signed(with secret: Data) throws -> Acknowledgement {
        let signature = try RelayWire.sign(
            secret: secret, domain: RelayWire.acknowledgementDomain,
            value: signedJSON, maxBytes: RelayWire.maxEnvelopeBytes
        )
        return try Acknowledgement(
            schemaVersion: schemaVersion, deviceID: deviceID, journalID: journalID,
            sequence: sequence, entryID: entryID, serverEntryID: serverEntryID,
            status: status, timestamp: timestamp, resultReference: resultReference,
            requestID: requestID, reasonCode: reasonCode, reasonDetail: reasonDetail,
            signature: signature, ackKeyID: ackKeyID
        )
    }

    public func verify(serverSecret: Data) throws {
        try RelayWire.verify(
            secret: serverSecret, domain: RelayWire.acknowledgementDomain,
            value: signedJSON, signature: signature, maxBytes: RelayWire.maxEnvelopeBytes
        )
    }

    public func verifyDevice(
        secret: Data,
        deviceID: String? = nil,
        ackKeyID: String? = nil,
        expiresAt: Int64? = nil
    ) throws {
        try verify(serverSecret: secret)
        if let deviceID {
            let expected = try RelayValidation.identifierValue(deviceID, "device_id")
            guard self.deviceID == expected else {
                throw RelayError.integrity(
                    "acknowledgement is bound to another device",
                    code: "ack_device_binding_mismatch"
                )
            }
        }
        guard let signedKeyID = self.ackKeyID else {
            throw RelayError.authentication(
                "acknowledgement has no device key ID", code: "ack_key_missing"
            )
        }
        if let ackKeyID {
            let expected = try RelayValidation.identifierValue(ackKeyID, "ack_key_id")
            guard signedKeyID == expected else {
                throw RelayError.integrity(
                    "acknowledgement uses another key", code: "ack_key_binding_mismatch"
                )
            }
        }
        if let expiresAt {
            let expiry = try RelayValidation.unixSecondsValue(expiresAt, "ack key expires_at")
            let signedAt = try RelayValidation.timestampSeconds(timestamp)
            guard signedAt < expiry else {
                throw RelayError.authorization(
                    "acknowledgement was signed after key expiry", code: "ack_key_expired"
                )
            }
        }
    }
}

public struct JournalReceipt: Equatable, Sendable {
    public let schemaVersion: Int
    public let deviceID: String
    public let journalID: String
    public let sequence: Int64
    public let acknowledgements: [Acknowledgement]

    public init(
        schemaVersion: Int = RelayWire.schemaVersion,
        deviceID: String,
        journalID: String,
        sequence: Int64,
        acknowledgements: [Acknowledgement]
    ) throws {
        guard schemaVersion == RelayWire.schemaVersion else {
            throw RelayError.validation("schema_version must equal the supported schema version")
        }
        self.schemaVersion = schemaVersion
        self.deviceID = try RelayValidation.identifierValue(deviceID, "device_id")
        self.journalID = try RelayValidation.identifierValue(journalID, "journal_id")
        self.sequence = try RelayValidation.integerValue(
            sequence, "sequence", minimum: 1, maximum: RelayWire.maxInt64
        )
        self.acknowledgements = acknowledgements
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "journal receipt")
        try RelayValidation.fields(
            object,
            required: ["schema_version", "device_id", "journal_id", "sequence", "acknowledgements"]
        )
        guard case .integer(let schemaToken) = object["schema_version"]!,
              schemaToken == String(RelayWire.schemaVersion),
              case .array(let rawAcknowledgements) = object["acknowledgements"]! else {
            throw RelayError.validation("journal receipt has an invalid schema or acknowledgements")
        }
        try self.init(
            schemaVersion: RelayWire.schemaVersion,
            deviceID: RelayValidation.identifier(object["device_id"]!, "device_id"),
            journalID: RelayValidation.identifier(object["journal_id"]!, "journal_id"),
            sequence: RelayValidation.integer(
                object["sequence"]!, "sequence", minimum: 1, maximum: RelayWire.maxInt64
            ),
            acknowledgements: try rawAcknowledgements.map { try Acknowledgement(json: $0) }
        )
    }

    public var json: RelayJSON {
        .object([
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "journal_id": .string(journalID),
            "sequence": .int64(sequence),
            "acknowledgements": .array(acknowledgements.map(\.json)),
        ])
    }
}

public struct RelayDeltaChange: Equatable, Sendable {
    public let revision: Int64?
    public let entity: String
    public let entityID: Int
    public let operation: String
    public let row: [String: RelayJSON]?

    public init(
        revision: Int64?,
        entity: String,
        entityID: Int,
        operation: String,
        row: [String: RelayJSON]? = nil
    ) throws {
        guard RelayWire.deltaEntities.contains(entity) else {
            throw RelayError.authorization("unknown delta entity", code: "entity_not_allowed")
        }
        _ = try RelayValidation.integerValue(Int64(entityID), "entity_id")
        if let revision {
            _ = try RelayValidation.integerValue(revision, "revision", minimum: 0)
        }
        guard RelayWire.deltaOperations.contains(operation) else {
            throw RelayError.validation("unknown delta operation")
        }
        if operation == "delete" {
            guard row == nil else { throw RelayError.validation("delete delta must contain only a tombstone") }
        } else if operation == "snapshot" {
            guard revision == nil else { throw RelayError.validation("baseline snapshot must not claim a log revision") }
            guard row != nil else { throw RelayError.validation("baseline snapshot row is missing") }
        } else {
            guard revision != nil, row != nil else {
                throw RelayError.validation("revisioned delta requires a revision and row snapshot")
            }
        }
        if var row {
            _ = try RelayWire.canonicalData(.object(row), maxBytes: 64 * 1024)
            guard rowIDMatches(row["id"], entityID: entityID) else {
                throw RelayError.validation("delta row ID does not match its identity")
            }
            self.row = row
        } else {
            self.row = nil
        }
        self.revision = revision
        self.entity = entity
        self.entityID = entityID
        self.operation = operation
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "delta change", maxBytes: 64 * 1024)
        try RelayValidation.fields(
            object, required: ["revision", "entity", "entity_id", "operation"], optional: ["row"]
        )
        let revision: Int64?
        if let raw = object["revision"], raw != .null {
            revision = try RelayValidation.integer(raw, "revision", minimum: 0)
        } else {
            revision = nil
        }
        let row: [String: RelayJSON]?
        if let raw = object["row"], raw != .null {
            row = try RelayValidation.object(raw, name: "delta row", maxBytes: 64 * 1024)
        } else {
            row = nil
        }
        try self.init(
            revision: revision,
            entity: RelayValidation.string(object["entity"]!, "entity"),
            entityID: Int(try RelayValidation.integer(object["entity_id"]!, "entity_id")),
            operation: RelayValidation.string(object["operation"]!, "operation"),
            row: row
        )
    }

    public var json: RelayJSON {
        var object: [String: RelayJSON] = [
            "revision": revision.map(RelayJSON.int64) ?? .null,
            "entity": .string(entity),
            "entity_id": .int(entityID),
            "operation": .string(operation),
        ]
        if let row { object["row"] = .object(row) }
        return .object(object)
    }

    private func rowIDMatches(_ value: RelayJSON?, entityID: Int) -> Bool {
        guard let value else { return false }
        switch value {
        case .integer(let token): return token == String(entityID)
        case .number(let number): return number == Double(entityID)
        case .bool(let boolean): return boolean && entityID == 1
        default: return false
        }
    }
}

public struct DeviceDeltaBatch: Equatable, Sendable {
    public let schemaVersion: Int
    public let deviceID: String
    public let userID: String
    public let ackKeyID: String
    public let issuedAt: Int64
    public let expiresAt: Int64
    public let baseline: Bool
    public let baselineComplete: Bool
    public let fromRevision: Int64
    public let toRevision: Int64
    public let changes: [RelayDeltaChange]
    public let timestamp: String
    public let signature: String

    public init(
        schemaVersion: Int = RelayWire.schemaVersion,
        deviceID: String,
        userID: String,
        ackKeyID: String,
        issuedAt: Int64,
        expiresAt: Int64,
        baseline: Bool,
        baselineComplete: Bool,
        fromRevision: Int64,
        toRevision: Int64,
        changes: [RelayDeltaChange],
        timestamp: String,
        signature: String = ""
    ) throws {
        guard schemaVersion == RelayWire.schemaVersion else {
            throw RelayError.validation("schema_version must equal the supported schema version")
        }
        self.schemaVersion = schemaVersion
        self.deviceID = try RelayValidation.identifierValue(deviceID, "device_id")
        self.userID = try RelayValidation.textValue(userID, "user_id", maximum: RelayWire.maxIDLength)
        self.ackKeyID = try RelayValidation.identifierValue(ackKeyID, "ack_key_id")
        self.issuedAt = try RelayValidation.unixSecondsValue(issuedAt, "issued_at")
        self.expiresAt = try RelayValidation.unixSecondsValue(expiresAt, "expires_at")
        guard expiresAt > issuedAt else {
            throw RelayError.validation("expires_at must be later than issued_at")
        }
        self.baseline = try RelayValidation.booleanValue(baseline, "baseline")
        self.baselineComplete = try RelayValidation.booleanValue(baselineComplete, "baseline_complete")
        self.fromRevision = try RelayValidation.integerValue(fromRevision, "from_revision", minimum: 0)
        self.toRevision = try RelayValidation.integerValue(toRevision, "to_revision", minimum: 0)
        guard toRevision >= fromRevision else {
            throw RelayError.validation("to_revision precedes from_revision")
        }
        if baseline && fromRevision != 0 {
            throw RelayError.validation("baseline must start at revision zero")
        }
        if !baseline && toRevision <= fromRevision {
            throw RelayError.validation("ordered delta must advance the revision")
        }
        guard changes.count <= RelayWire.maxDeltaChanges else {
            throw RelayError.validation("delta change count is outside the supported range")
        }
        if baseline && changes.contains(where: { $0.operation != "snapshot" }) {
            throw RelayError.validation("baseline may contain only current-row snapshots")
        }
        if !baseline && changes.contains(where: { $0.operation == "snapshot" }) {
            throw RelayError.validation("ordered delta cannot contain baseline snapshots")
        }
        let revisions = changes.compactMap(\.revision)
        guard revisions == Array(Set(revisions)).sorted() else {
            throw RelayError.validation("delta revisions must be strictly increasing")
        }
        if let first = revisions.first, let last = revisions.last,
           first <= fromRevision || last > toRevision {
            throw RelayError.validation("delta revisions fall outside the declared cursor range")
        }
        self.changes = changes
        self.timestamp = try RelayValidation.timestampValue(timestamp, "timestamp")
        self.signature = try RelayValidation.signatureValue(signature)
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "delta batch")
        let required: Set<String> = [
            "schema_version", "device_id", "user_id", "ack_key_id", "issued_at",
            "expires_at", "baseline", "baseline_complete", "from_revision",
            "to_revision", "changes", "timestamp",
        ]
        try RelayValidation.fields(object, required: required, optional: ["signature"])
        guard case .integer(let schemaToken) = object["schema_version"]!,
              schemaToken == String(RelayWire.schemaVersion),
              case .array(let rawChanges) = object["changes"]! else {
            throw RelayError.validation("delta batch has an invalid schema or changes")
        }
        let userID: String
        if let rawUserID = object["user_id"], case .integer(let token) = rawUserID {
            guard let number = Int64(token),
                  number >= 1, number <= Int64(RelayWire.maxDatabaseID) else {
                throw RelayError.validation("user_id must be an integer or bounded string")
            }
            userID = String(number)
        } else {
            userID = try RelayValidation.text(object["user_id"]!, "user_id", maximum: RelayWire.maxIDLength)
        }
        let signature: String
        if let raw = object["signature"] {
            signature = try RelayValidation.signature(raw)
        } else {
            signature = ""
        }
        try self.init(
            schemaVersion: RelayWire.schemaVersion,
            deviceID: RelayValidation.identifier(object["device_id"]!, "device_id"),
            userID: userID,
            ackKeyID: RelayValidation.identifier(object["ack_key_id"]!, "ack_key_id"),
            issuedAt: RelayValidation.unixSeconds(object["issued_at"]!, "issued_at"),
            expiresAt: RelayValidation.unixSeconds(object["expires_at"]!, "expires_at"),
            baseline: RelayValidation.boolean(object["baseline"]!, "baseline"),
            baselineComplete: RelayValidation.boolean(object["baseline_complete"]!, "baseline_complete"),
            fromRevision: RelayValidation.integer(object["from_revision"]!, "from_revision", minimum: 0),
            toRevision: RelayValidation.integer(object["to_revision"]!, "to_revision", minimum: 0),
            changes: try rawChanges.map { try RelayDeltaChange(json: $0) },
            timestamp: RelayValidation.timestamp(object["timestamp"]!, "timestamp"),
            signature: signature
        )
    }

    public var signedJSON: RelayJSON {
        .object([
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "user_id": .string(userID),
            "ack_key_id": .string(ackKeyID),
            "issued_at": .int64(issuedAt),
            "expires_at": .int64(expiresAt),
            "baseline": .bool(baseline),
            "baseline_complete": .bool(baselineComplete),
            "from_revision": .int64(fromRevision),
            "to_revision": .int64(toRevision),
            "changes": .array(changes.map(\.json)),
            "timestamp": .string(timestamp),
        ])
    }

    public var json: RelayJSON {
        .object([
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "user_id": .string(userID),
            "ack_key_id": .string(ackKeyID),
            "issued_at": .int64(issuedAt),
            "expires_at": .int64(expiresAt),
            "baseline": .bool(baseline),
            "baseline_complete": .bool(baselineComplete),
            "from_revision": .int64(fromRevision),
            "to_revision": .int64(toRevision),
            "changes": .array(changes.map(\.json)),
            "timestamp": .string(timestamp),
            "signature": .string(signature),
        ])
    }

    public var contentID: String {
        get throws {
            try RelayWire.contentID(signedJSON)
        }
    }

    public func signed(with secret: Data) throws -> DeviceDeltaBatch {
        let signature = try RelayWire.sign(
            secret: secret, domain: RelayWire.deltaDomain, value: signedJSON
        )
        return try DeviceDeltaBatch(
            schemaVersion: schemaVersion, deviceID: deviceID, userID: userID,
            ackKeyID: ackKeyID, issuedAt: issuedAt, expiresAt: expiresAt,
            baseline: baseline, baselineComplete: baselineComplete,
            fromRevision: fromRevision, toRevision: toRevision, changes: changes,
            timestamp: timestamp, signature: signature
        )
    }

    public func verify(
        secret: Data,
        deviceID: String? = nil,
        userID: String? = nil,
        ackKeyID: String? = nil,
        expiresAt: Int64? = nil
    ) throws {
        try RelayWire.verify(
            secret: secret, domain: RelayWire.deltaDomain,
            value: signedJSON, signature: signature
        )
        if let deviceID {
            let expected = try RelayValidation.identifierValue(deviceID, "device_id")
            guard self.deviceID == expected else {
                throw RelayError.integrity(
                    "delta is bound to another device", code: "delta_device_binding_mismatch"
                )
            }
        }
        if let userID, self.userID != userID {
            throw RelayError.integrity(
                "delta is bound to another user", code: "delta_user_binding_mismatch"
            )
        }
        if let ackKeyID {
            let expected = try RelayValidation.identifierValue(ackKeyID, "ack_key_id")
            guard self.ackKeyID == expected else {
                throw RelayError.integrity(
                    "delta uses another key", code: "delta_key_binding_mismatch"
                )
            }
        }
        let effectiveExpiry: Int64
        if let expiresAt {
            effectiveExpiry = try RelayValidation.unixSecondsValue(expiresAt, "expires_at")
        } else {
            effectiveExpiry = self.expiresAt
        }
        let signedAt = try RelayValidation.timestampSeconds(timestamp)
        guard signedAt < effectiveExpiry else {
            throw RelayError.authorization(
                "delta was signed after key expiry", code: "delta_key_expired"
            )
        }
    }
}
