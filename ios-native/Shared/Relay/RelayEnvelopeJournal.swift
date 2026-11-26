import Foundation

public struct EntityPermission: Hashable, Sendable {
    public let entity: String
    public let operation: String

    public init(entity: String, operation: String) throws {
        guard RelayWire.createEntities.contains(entity), operation == "create" else {
            throw RelayError.authorization(
                "entity/operation is not on the initial create-only allowlist",
                code: "operation_not_allowed"
            )
        }
        self.entity = entity
        self.operation = operation
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "permission", maxBytes: RelayWire.maxEnvelopeBytes)
        try RelayValidation.fields(object, required: ["entity", "operation"])
        try self.init(
            entity: RelayValidation.string(object["entity"]!, "entity"),
            operation: RelayValidation.string(object["operation"]!, "operation")
        )
    }

    public static func fromJSON(_ value: RelayJSON) throws -> EntityPermission {
        try EntityPermission(json: value)
    }

    public var json: RelayJSON {
        .object(["entity": .string(entity), "operation": .string(operation)])
    }
}

public struct RevocationState: Equatable, Sendable {
    public let revoked: Bool
    public let revocationVersion: Int64

    public init(revoked: Bool, revocationVersion: Int64) throws {
        self.revoked = try RelayValidation.booleanValue(revoked, "revoked")
        self.revocationVersion = try RelayValidation.integerValue(
            revocationVersion, "revocation_version", minimum: 0
        )
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "revocation state", maxBytes: RelayWire.maxEnvelopeBytes)
        try RelayValidation.fields(object, required: ["revoked", "revocation_version"])
        try self.init(
            revoked: RelayValidation.boolean(object["revoked"]!, "revoked"),
            revocationVersion: RelayValidation.integer(
                object["revocation_version"]!, "revocation_version", minimum: 0
            )
        )
    }

    public var json: RelayJSON {
        .object([
            "revoked": .bool(revoked),
            "revocation_version": .int64(revocationVersion),
        ])
    }
}

public struct DeviceEnvelope: Equatable, Sendable {
    public let schemaVersion: Int
    public let deviceID: String
    public let userID: String
    public let issuedAt: Int64
    public let expiresAt: Int64
    public let keyID: String
    public let permissions: [EntityPermission]
    public let revoked: Bool
    public let revocationVersion: Int64
    public let signature: String

    public init(
        schemaVersion: Int = RelayWire.schemaVersion,
        deviceID: String,
        userID: String,
        issuedAt: Int64,
        expiresAt: Int64,
        keyID: String,
        permissions: [EntityPermission],
        revoked: Bool,
        revocationVersion: Int64,
        signature: String = ""
    ) throws {
        guard schemaVersion == RelayWire.schemaVersion else {
            throw RelayError.validation("schema_version must equal the supported schema version")
        }
        self.schemaVersion = schemaVersion
        self.deviceID = try RelayValidation.identifierValue(deviceID, "device_id")
        self.userID = try RelayValidation.textValue(userID, "user_id", maximum: RelayWire.maxIDLength)
        self.issuedAt = try RelayValidation.unixSecondsValue(issuedAt, "issued_at")
        self.expiresAt = try RelayValidation.unixSecondsValue(expiresAt, "expires_at")
        guard expiresAt > issuedAt else {
            throw RelayError.validation("expires_at must be later than issued_at")
        }
        self.keyID = try RelayValidation.identifierValue(keyID, "key_id")
        guard !permissions.isEmpty else {
            throw RelayError.validation("permissions must be a non-empty sequence")
        }
        // Python's direct constructor canonicalizes permissions as a sorted set.
        self.permissions = Array(Set(permissions)).sorted {
            $0.entity == $1.entity ? $0.operation < $1.operation : $0.entity < $1.entity
        }
        self.revoked = try RelayValidation.booleanValue(revoked, "revoked")
        self.revocationVersion = try RelayValidation.integerValue(
            revocationVersion, "revocation_version", minimum: 0
        )
        self.signature = try RelayValidation.signatureValue(signature)
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "device envelope", maxBytes: RelayWire.maxEnvelopeBytes)
        let required: Set<String> = [
            "schema_version", "device_id", "user_id", "issued_at", "expires_at",
            "key_id", "permissions", "revoked", "revocation_version",
        ]
        try RelayValidation.fields(object, required: required, optional: ["signature"])
        guard case .integer(let schemaToken) = object["schema_version"]!,
              schemaToken == String(RelayWire.schemaVersion) else {
            throw RelayError.validation("schema_version must be an integer equal to the supported version")
        }
        guard case .array(let rawPermissions) = object["permissions"]!, !rawPermissions.isEmpty else {
            throw RelayError.validation("permissions must be a non-empty JSON array")
        }
        var permissions = [EntityPermission]()
        var seen = Set<EntityPermission>()
        for raw in rawPermissions {
            let permission = try EntityPermission(json: raw)
            guard seen.insert(permission).inserted else {
                throw RelayError.validation("duplicate permission")
            }
            permissions.append(permission)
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
        if let rawSignature = object["signature"] {
            signature = try RelayValidation.signature(rawSignature)
        } else {
            signature = ""
        }
        try self.init(
            schemaVersion: RelayWire.schemaVersion,
            deviceID: RelayValidation.identifier(object["device_id"]!, "device_id"),
            userID: userID,
            issuedAt: RelayValidation.unixSeconds(object["issued_at"]!, "issued_at"),
            expiresAt: RelayValidation.unixSeconds(object["expires_at"]!, "expires_at"),
            keyID: RelayValidation.identifier(object["key_id"]!, "key_id"),
            permissions: permissions,
            revoked: RelayValidation.boolean(object["revoked"]!, "revoked"),
            revocationVersion: RelayValidation.integer(
                object["revocation_version"]!, "revocation_version", minimum: 0
            ),
            signature: signature
        )
    }

    public static func fromJSON(_ value: RelayJSON) throws -> DeviceEnvelope {
        try DeviceEnvelope(json: value)
    }

    public static func fromData(_ data: Data) throws -> DeviceEnvelope {
        try DeviceEnvelope(json: RelayJSON.parse(data, maxBytes: RelayWire.maxEnvelopeBytes))
    }

    public var signedJSON: RelayJSON {
        .object([
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "user_id": .string(userID),
            "issued_at": .int64(issuedAt),
            "expires_at": .int64(expiresAt),
            "key_id": .string(keyID),
            "permissions": .array(permissions.map(\.json)),
            "revoked": .bool(revoked),
            "revocation_version": .int64(revocationVersion),
        ])
    }

    public var json: RelayJSON {
        var object: [String: RelayJSON] = [
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "user_id": .string(userID),
            "issued_at": .int64(issuedAt),
            "expires_at": .int64(expiresAt),
            "key_id": .string(keyID),
            "permissions": .array(permissions.map(\.json)),
            "revoked": .bool(revoked),
            "revocation_version": .int64(revocationVersion),
            "signature": .string(signature),
        ]
        return .object(object)
    }

    public var contentID: String {
        get throws {
            try RelayWire.contentID(signedJSON, maxBytes: RelayWire.maxEnvelopeBytes)
        }
    }

    public func signed(with secret: Data) throws -> DeviceEnvelope {
        let signature = try RelayWire.sign(
            secret: secret, domain: RelayWire.envelopeDomain,
            value: signedJSON, maxBytes: RelayWire.maxEnvelopeBytes
        )
        return try DeviceEnvelope(
            schemaVersion: schemaVersion, deviceID: deviceID, userID: userID,
            issuedAt: issuedAt, expiresAt: expiresAt, keyID: keyID,
            permissions: permissions, revoked: revoked,
            revocationVersion: revocationVersion, signature: signature
        )
    }

    public func verifySignature(with secret: Data) throws {
        try RelayWire.verify(
            secret: secret, domain: RelayWire.envelopeDomain,
            value: signedJSON, signature: signature, maxBytes: RelayWire.maxEnvelopeBytes
        )
    }

    public func verify(with secret: Data, revocation: RevocationState, now: Int64) throws {
        try verifySignature(with: secret)
        guard revocation.revocationVersion == revocationVersion else {
            throw RelayError.authorization("device revocation version is stale", code: "stale_revocation_state")
        }
        guard !revoked && !revocation.revoked else {
            throw RelayError.authorization("device is revoked", code: "device_revoked")
        }
        let current = try RelayValidation.unixSecondsValue(now, "now")
        guard current < expiresAt else {
            throw RelayError.authorization("device envelope has expired", code: "envelope_expired")
        }
        guard current >= issuedAt else {
            throw RelayError.authorization("device envelope is not yet valid", code: "envelope_not_yet_valid")
        }
    }
}

public struct JournalEntry: Equatable, Sendable {
    public let entryID: String
    public let entity: String
    public let operation: String
    public let payload: [String: RelayJSON]
    public let idempotencyKey: String
    public let baseRevision: Int64?

    public init(
        entryID: String,
        entity: String,
        operation: String,
        payload: [String: RelayJSON],
        idempotencyKey: String,
        baseRevision: Int64? = nil
    ) throws {
        self.entryID = try RelayValidation.identifierValue(entryID, "entry_id")
        _ = try EntityPermission(entity: entity, operation: operation)
        self.entity = entity
        self.operation = operation
        self.payload = try RelayPayloads.validate(entity: entity, payload: payload)
        self.idempotencyKey = try RelayValidation.identifierValue(idempotencyKey, "idempotency_key")
        if let baseRevision {
            self.baseRevision = try RelayValidation.integerValue(
                baseRevision, "base_revision", minimum: 0
            )
        } else {
            self.baseRevision = nil
        }
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(
            json, name: "journal entry", maxBytes: RelayWire.maxPayloadBytes + 2048
        )
        let required: Set<String> = ["entry_id", "entity", "operation", "payload", "idempotency_key"]
        try RelayValidation.fields(object, required: required, optional: ["base_revision"])
        let baseRevision: Int64?
        if let raw = object["base_revision"], raw != .null {
            baseRevision = try RelayValidation.integer(raw, "base_revision", minimum: 0)
        } else {
            baseRevision = nil
        }
        let entity = try RelayValidation.string(object["entity"]!, "entity")
        let operation = try RelayValidation.string(object["operation"]!, "operation")
        try self.init(
            entryID: RelayValidation.identifier(object["entry_id"]!, "entry_id"),
            entity: entity,
            operation: operation,
            payload: try RelayPayloads.validate(entity: entity, payload: object["payload"]!),
            idempotencyKey: RelayValidation.identifier(object["idempotency_key"]!, "idempotency_key"),
            baseRevision: baseRevision
        )
    }

    public var json: RelayJSON {
        var object: [String: RelayJSON] = [
            "entry_id": .string(entryID),
            "entity": .string(entity),
            "operation": .string(operation),
            "payload": .object(payload),
            "idempotency_key": .string(idempotencyKey),
        ]
        if let baseRevision { object["base_revision"] = .int64(baseRevision) }
        return .object(object)
    }

    public var payloadID: String {
        get throws {
            try RelayWire.contentID(.object(payload), maxBytes: RelayWire.maxPayloadBytes)
        }
    }

    public var requestJSON: RelayJSON {
        var object: [String: RelayJSON] = [
            "schema_version": .int(RelayWire.schemaVersion),
            "entity": .string(entity),
            "operation": .string(operation),
            "payload": .object(payload),
            "idempotency_key": .string(idempotencyKey),
        ]
        if let baseRevision { object["base_revision"] = .int64(baseRevision) }
        return .object(object)
    }

    public var requestID: String {
        get throws {
            try RelayWire.contentID(requestJSON, maxBytes: RelayWire.maxPayloadBytes + 2048)
        }
    }
}

public struct Journal: Equatable, Sendable {
    public let schemaVersion: Int
    public let deviceID: String
    public let journalID: String
    public let sequence: Int64
    public let createdAt: String
    public let envelopeID: String
    public let entries: [JournalEntry]
    public let entriesDigest: String
    public let signature: String

    public init(
        schemaVersion: Int = RelayWire.schemaVersion,
        deviceID: String,
        journalID: String,
        sequence: Int64,
        createdAt: String,
        envelopeID: String,
        entries: [JournalEntry],
        entriesDigest: String,
        signature: String = ""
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
        self.createdAt = try RelayValidation.timestampValue(createdAt, "created_at")
        self.envelopeID = try RelayValidation.hashValue(envelopeID, "envelope_id")
        guard !entries.isEmpty, entries.count <= RelayWire.maxJournalEntries else {
            throw RelayError.validation("journal entries count is outside the supported range")
        }
        self.entries = entries
        self.entriesDigest = try RelayValidation.hashValue(entriesDigest, "entries_digest")
        let expected = try RelayWire.contentID(.array(entries.map(\.json)))
        guard entriesDigest == expected else {
            throw RelayError.integrity("journal entries digest does not match", code: "entries_digest_mismatch")
        }
        self.signature = try RelayValidation.signatureValue(signature)
    }

    public init(json: RelayJSON) throws {
        let object = try RelayValidation.object(json, name: "journal")
        let required: Set<String> = [
            "schema_version", "device_id", "journal_id", "sequence", "created_at",
            "envelope_id", "entries", "entries_digest",
        ]
        try RelayValidation.fields(object, required: required, optional: ["signature"])
        guard case .integer(let schemaToken) = object["schema_version"]!,
              schemaToken == String(RelayWire.schemaVersion) else {
            throw RelayError.validation("schema_version must be an integer equal to the supported version")
        }
        guard case .array(let rawEntries) = object["entries"]!,
              !rawEntries.isEmpty, rawEntries.count <= RelayWire.maxJournalEntries else {
            throw RelayError.validation("entries must be a bounded non-empty JSON array")
        }
        let signature: String
        if let rawSignature = object["signature"] {
            signature = try RelayValidation.signature(rawSignature)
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
            createdAt: RelayValidation.timestamp(object["created_at"]!, "created_at"),
            envelopeID: RelayValidation.hash(object["envelope_id"]!, "envelope_id"),
            entries: try rawEntries.map { try JournalEntry(json: $0) },
            entriesDigest: RelayValidation.hash(object["entries_digest"]!, "entries_digest"),
            signature: signature
        )
    }

    public static func build(
        envelope: DeviceEnvelope,
        journalID: String,
        sequence: Int64,
        createdAt: String,
        entries: [JournalEntry]
    ) throws -> Journal {
        try Journal(
            deviceID: envelope.deviceID, journalID: journalID, sequence: sequence,
            createdAt: createdAt, envelopeID: envelope.contentID, entries: entries,
            entriesDigest: RelayWire.contentID(.array(entries.map(\.json)))
        )
    }

    public var signedJSON: RelayJSON {
        .object([
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "journal_id": .string(journalID),
            "sequence": .int64(sequence),
            "created_at": .string(createdAt),
            "envelope_id": .string(envelopeID),
            "entries_digest": .string(entriesDigest),
        ])
    }

    public var json: RelayJSON {
        .object([
            "schema_version": .int(schemaVersion),
            "device_id": .string(deviceID),
            "journal_id": .string(journalID),
            "sequence": .int64(sequence),
            "created_at": .string(createdAt),
            "envelope_id": .string(envelopeID),
            "entries": .array(entries.map(\.json)),
            "entries_digest": .string(entriesDigest),
            "signature": .string(signature),
        ])
    }

    public var contentID: String {
        get throws {
            try RelayWire.contentID(signedJSON)
        }
    }

    public func signed(with secret: Data) throws -> Journal {
        let signature = try RelayWire.sign(
            secret: secret, domain: RelayWire.journalDomain, value: signedJSON
        )
        return try Journal(
            schemaVersion: schemaVersion, deviceID: deviceID, journalID: journalID,
            sequence: sequence, createdAt: createdAt, envelopeID: envelopeID,
            entries: entries, entriesDigest: entriesDigest, signature: signature
        )
    }

    public func verify(envelope: DeviceEnvelope, secret: Data) throws {
        _ = try RelayWire.validatedSecret(secret, name: "device secret")
        guard deviceID == envelope.deviceID, envelopeID == try envelope.contentID else {
            throw RelayError.integrity(
                "journal is not bound to this device envelope", code: "journal_binding_mismatch"
            )
        }
        try RelayWire.verify(
            secret: secret, domain: RelayWire.journalDomain,
            value: signedJSON, signature: signature
        )
    }
}
