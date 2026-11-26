import Foundation

public struct RelayACKKey: Codable, Equatable, Sendable {
    public let keyID: String
    public let issuedAt: Int64
    public let expiresAt: Int64
    public let secret: Data

    public init(keyID: String, issuedAt: Int64, expiresAt: Int64, secret: Data) throws {
        self.keyID = try RelayValidation.identifierValue(keyID, "ack_key_id")
        self.issuedAt = try RelayValidation.unixSecondsValue(issuedAt, "issued_at")
        self.expiresAt = try RelayValidation.unixSecondsValue(expiresAt, "expires_at")
        guard expiresAt > issuedAt else { throw RelayError.validation("ack key expiry must follow issuance") }
        _ = try RelayWire.validatedSecret(secret, name: "ack verification secret")
        self.secret = secret
    }

    enum CodingKeys: String, CodingKey {
        case keyID = "keyID", issuedAt = "issued_at", expiresAt = "expires_at", secret
        case wireKeyID = "ack_key_id"
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        let keyID: String
        if let stored = try values.decodeIfPresent(String.self, forKey: .keyID) {
            keyID = stored
        } else {
            keyID = try values.decode(String.self, forKey: .wireKeyID)
        }
        try self.init(keyID: keyID,
                      issuedAt: values.decode(Int64.self, forKey: .issuedAt),
                      expiresAt: values.decode(Int64.self, forKey: .expiresAt),
                      secret: values.decode(Data.self, forKey: .secret))
    }

    public func encode(to encoder: Encoder) throws {
        var values = encoder.container(keyedBy: CodingKeys.self)
        try values.encode(keyID, forKey: .keyID)
        try values.encode(issuedAt, forKey: .issuedAt)
        try values.encode(expiresAt, forKey: .expiresAt)
        try values.encode(secret, forKey: .secret)
    }
}

/// Keychain-backed enrollment state. The upload signing secret and every ACK verification
/// secret are distinct values and are never returned to UI or included in error descriptions.
public struct RelayEnrollment: Codable, Equatable, Sendable {
    public let deviceID: String
    public let userID: String
    public let keyID: String
    public let issuedAt: Int64
    public let expiresAt: Int64
    public let uploadSecret: Data
    public let ackKeys: [RelayACKKey]
    public let envelopeData: Data

    public init(deviceID: String, userID: String, keyID: String, issuedAt: Int64, expiresAt: Int64,
                uploadSecret: Data, ackKeys: [RelayACKKey], envelopeData: Data) throws {
        self.deviceID = try RelayValidation.identifierValue(deviceID, "device_id")
        self.userID = try RelayValidation.textValue(userID, "user_id", maximum: RelayWire.maxIDLength)
        self.keyID = try RelayValidation.identifierValue(keyID, "key_id")
        self.issuedAt = try RelayValidation.unixSecondsValue(issuedAt, "issued_at")
        self.expiresAt = try RelayValidation.unixSecondsValue(expiresAt, "expires_at")
        guard expiresAt > issuedAt else { throw RelayError.validation("upload key expiry must follow issuance") }
        _ = try RelayWire.validatedSecret(uploadSecret, name: "upload signing secret")
        guard !ackKeys.isEmpty, ackKeys.count <= 16 else { throw RelayError.validation("ACK key history is invalid") }
        for key in ackKeys { _ = try RelayACKKey(keyID: key.keyID, issuedAt: key.issuedAt,
                                               expiresAt: key.expiresAt, secret: key.secret) }
        self.uploadSecret = uploadSecret
        self.ackKeys = ackKeys
        self.envelopeData = envelopeData
        let envelope = try verifiedEnvelope(now: issuedAt)
        guard envelope.deviceID == deviceID, envelope.userID == userID, envelope.keyID == keyID,
              envelope.issuedAt == issuedAt, envelope.expiresAt == expiresAt else {
            throw RelayError.integrity("stored envelope binding is invalid", code: "stored_envelope_mismatch")
        }
    }

    public var activeACKKey: RelayACKKey { ackKeys[0] }

    public func verifiedEnvelope(now: Int64) throws -> DeviceEnvelope {
        let envelope = try DeviceEnvelope.fromData(envelopeData)
        try envelope.verifySignature(with: uploadSecret)
        guard envelope.deviceID == deviceID, envelope.userID == userID, envelope.keyID == keyID,
              envelope.issuedAt == issuedAt, envelope.expiresAt == expiresAt,
              !envelope.revoked, now >= envelope.issuedAt, now < envelope.expiresAt else {
            throw RelayError.authorization("stored device envelope is outside its authorized state",
                                           code: envelope.revoked ? "device_revoked" : "envelope_expired")
        }
        return envelope
    }

    public static func parse(_ json: RelayJSON, expectedDeviceID: String, expectedUserID: String,
                             permissions: [EntityPermission], now: Int64) throws -> RelayEnrollment {
        let object = try RelayValidation.object(json, name: "enrollment", maxBytes: 64 * 1024)
        try RelayValidation.fields(
            object,
            required: ["device_id", "user_id", "key_id", "issued_at", "expires_at", "secret",
                       "secret_encoding", "secret_bytes", "ack_verification"],
            optional: ["enrolled_at"]
        )
        let deviceID = try RelayValidation.identifier(object["device_id"]!, "device_id")
        let userID: String
        if case .integer(let token) = object["user_id"]!, let number = Int64(token) {
            userID = String(number)
        } else {
            userID = try RelayValidation.text(object["user_id"]!, "user_id", maximum: RelayWire.maxIDLength)
        }
        guard deviceID == expectedDeviceID, userID == expectedUserID, !permissions.isEmpty else {
            throw RelayError.integrity("enrollment identity does not match this device and user",
                                       code: "device_identity_mismatch")
        }
        let issuedAt = try RelayValidation.unixSeconds(object["issued_at"]!, "issued_at")
        let expiresAt: Int64
        if object["expires_at"] == nil || object["expires_at"] == .null {
            expiresAt = RelayWire.maxUnixSeconds
        } else {
            expiresAt = try RelayValidation.unixSeconds(object["expires_at"]!, "expires_at")
        }
        let keyID = try RelayValidation.identifier(object["key_id"]!, "key_id")
        let uploadSecret = try decodeSecret(object["secret"]!, encoding: object["secret_encoding"]!,
                                            expectedBytes: object["secret_bytes"]!, name: "upload signing secret")
        let ackKey = try parseACKKey(object["ack_verification"]!)
        let unsigned = try DeviceEnvelope(
            deviceID: deviceID, userID: userID, issuedAt: issuedAt, expiresAt: expiresAt,
            keyID: keyID, permissions: permissions, revoked: false, revocationVersion: 0
        )
        let envelope = try unsigned.signed(with: uploadSecret)
        let enrollment = try RelayEnrollment(
            deviceID: deviceID, userID: userID, keyID: keyID, issuedAt: issuedAt, expiresAt: expiresAt,
            uploadSecret: uploadSecret, ackKeys: [ackKey], envelopeData: try envelope.json.canonicalData()
        )
        _ = try enrollment.verifiedEnvelope(now: now)
        return enrollment
    }

    public func applyingACKRotation(_ json: RelayJSON, now: Int64) throws -> RelayEnrollment {
        let object = try RelayValidation.object(json, name: "ack key rotation", maxBytes: 64 * 1024)
        try RelayValidation.fields(object, required: ["device_id", "ack_key_id", "issued_at", "expires_at",
                                                      "secret", "secret_encoding", "secret_bytes"])
        let deviceID = try RelayValidation.identifier(object["device_id"]!, "device_id")
        guard deviceID == self.deviceID else {
            throw RelayError.integrity("rotated ACK key belongs to another device", code: "device_identity_mismatch")
        }
        let key = try parseACKKey(object)
        guard !ackKeys.contains(where: { $0.keyID == key.keyID }) else {
            throw RelayError.integrity("rotated ACK key repeats a historical key", code: "key_id_conflict")
        }
        let retained = ackKeys.filter { $0.expiresAt > now }.prefix(15)
        let result = try RelayEnrollment(
            deviceID: deviceID, userID: userID, keyID: keyID, issuedAt: issuedAt, expiresAt: expiresAt,
            uploadSecret: uploadSecret, ackKeys: [key] + retained.map { $0 }, envelopeData: envelopeData
        )
        _ = try result.verifiedEnvelope(now: now)
        return result
    }

    private static func parseACKKey(_ json: RelayJSON) throws -> RelayACKKey {
        let object = try RelayValidation.object(json, name: "ack verification key", maxBytes: 16 * 1024)
        try RelayValidation.fields(object, required: ["ack_key_id", "issued_at", "expires_at", "secret",
                                                      "secret_encoding", "secret_bytes"])
        return try RelayACKKey(
            keyID: RelayValidation.identifier(object["ack_key_id"]!, "ack_key_id"),
            issuedAt: RelayValidation.unixSeconds(object["issued_at"]!, "issued_at"),
            expiresAt: RelayValidation.unixSeconds(object["expires_at"]!, "expires_at"),
            secret: decodeSecret(object["secret"]!, encoding: object["secret_encoding"]!,
                                 expectedBytes: object["secret_bytes"]!, name: "ack verification secret")
        )
    }

    private static func decodeSecret(_ value: RelayJSON, encoding: RelayJSON,
                                     expectedBytes: RelayJSON, name: String) throws -> Data {
        guard case .string(let encoded) = value, case .string(let encodingName) = encoding,
              encodingName == "base64url", encoded.utf8.count <= 344,
              !encoded.contains("="), !encoded.contains("+"), !encoded.contains("/") else {
            throw RelayError.authentication("\(name) encoding is invalid", code: "invalid_secret")
        }
        let count = try RelayValidation.integer(expectedBytes, "secret_bytes",
                                                minimum: RelayWire.minSecretBytes, maximum: RelayWire.maxSecretBytes)
        guard let data = Data(base64UrlEncoded: encoded), data.count == Int(count),
              data.base64URLString() == encoded else {
            throw RelayError.authentication("\(name) is invalid", code: "invalid_secret")
        }
        _ = try RelayWire.validatedSecret(data, name: name)
        return data
    }
}

public enum RelayPermissions {
    private static let keys: [String: [String]] = [
        "student": ["admissions"],
        "enrollment": ["enrollments", "students"],
        "payment": ["payments"],
        "billing": ["billing"],
    ]

    public static func envelopePermissions(_ user: ERPUser) throws -> [EntityPermission] {
        let permissions = try RelayWire.createEntities.sorted().compactMap { entity -> EntityPermission? in
            guard user.permits(any: keys[entity] ?? []) else { return nil }
            return try EntityPermission(entity: entity, operation: "create")
        }
        guard !permissions.isEmpty else {
            throw RelayError.authorization("user has no relay create permissions", code: "permission_denied")
        }
        return permissions
    }

    public static func allowedInboundEntities(_ user: ERPUser) -> Set<String> {
        Set(RelayWire.createEntities.filter { user.permits(any: keys[$0] ?? []) })
    }

    public static func authorizationDigest(_ user: ERPUser) throws -> String {
        let entities = allowedInboundEntities(user).sorted()
        return try RelayWire.contentID(.object(["entities": .array(entities.map(RelayJSON.string))]))
    }
}

private extension Data {
    init?(base64UrlEncoded text: String) {
        var normalized = text.replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        while normalized.count % 4 != 0 { normalized.append("=") }
        guard let data = Data(base64Encoded: normalized) else { return nil }
        self = data
    }

    func base64URLString() -> String {
        base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
}
