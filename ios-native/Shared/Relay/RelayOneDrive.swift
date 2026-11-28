import CryptoKit
import Foundation

/// Canonical immutable OneDrive relay locations. No caller-controlled path is interpolated
/// into Graph until every component has passed these parsers.
public enum RelayPaths {
    public static let root = "Namaste Buddha ERP/DEVICE_RELAY/v1"
    public static let inboxFolder = root + "/inbox"
    public static let acknowledgementFolder = root + "/acknowledgements"
    public static let deltaFolder = root + "/deltas"
    public static let sequenceWidth = 20
    public static let maxPathBytes = 1024
    public static let maxFileBytes = RelayWire.maxMessageBytes
    public static let maxPageSize = 200
    public static let maxListPages = 500
    public static let maxDeltaFiles = 20_000
    public static let maxSyncBytes = 64 * 1024 * 1024
    public static let maxBaselineRows = 50_000
    public static let maxDownloadRedirects = 5

    public static func inbox(deviceID: String, sequence: Int64, journalID: String) throws -> String {
        _ = try identifier(deviceID)
        _ = try identifier(journalID)
        try validateSequence(sequence)
        return "\(inboxFolder)/\(deviceID)/\(padded(sequence))-\(journalID).json"
    }

    public static func acknowledgement(deviceID: String, journalID: String) throws -> String {
        _ = try identifier(deviceID)
        _ = try identifier(journalID)
        return "\(acknowledgementFolder)/\(deviceID)/\(journalID).json"
    }

    public static func delta(deviceID: String, fromRevision: Int64, toRevision: Int64,
                             baseline: Bool, contentID: String) throws -> String {
        _ = try identifier(deviceID)
        try validateRevision(fromRevision)
        try validateRevision(toRevision)
        guard baseline ? fromRevision == 0 : toRevision > fromRevision else {
            throw RelayError.validation("delta cursor range is invalid", code: "invalid_relay_path")
        }
        guard RelayValidation.isHash(contentID) else {
            throw RelayError.validation("delta content ID is invalid", code: "invalid_relay_path")
        }
        let kind = baseline ? "b" : "d"
        return "\(deltaFolder)/\(deviceID)/\(padded(fromRevision))-\(padded(toRevision))-\(kind)-\(contentID.dropFirst(7).prefix(16)).json"
    }

    public static func parseInbox(_ path: String) throws -> InboxLocation {
        let parts = try childParts(path, folder: inboxFolder)
        guard parts.count == 2 else { throw invalidPath() }
        let deviceID = try identifier(parts[0])
        let nameParts = parts[1].split(separator: "-", maxSplits: 1, omittingEmptySubsequences: false)
        guard nameParts.count == 2, nameParts[0].count == sequenceWidth,
              nameParts[0].allSatisfy(\.isNumber), nameParts[1].hasSuffix(".json"),
              let sequence = Int64(nameParts[0]) else { throw invalidPath() }
        let journalID = try identifier(String(nameParts[1].dropLast(5)))
        let expected = try inbox(deviceID: deviceID, sequence: sequence, journalID: journalID)
        guard path == expected else { throw invalidPath() }
        return InboxLocation(deviceID: deviceID, sequence: sequence, journalID: journalID)
    }

    public static func parseAcknowledgement(_ path: String) throws -> AcknowledgementLocation {
        let parts = try childParts(path, folder: acknowledgementFolder)
        guard parts.count == 2 else { throw invalidPath() }
        let deviceID = try identifier(parts[0])
        guard parts[1].hasSuffix(".json") else { throw invalidPath() }
        let journalID = try identifier(String(parts[1].dropLast(5)))
        guard path == try acknowledgement(deviceID: deviceID, journalID: journalID) else { throw invalidPath() }
        return AcknowledgementLocation(deviceID: deviceID, journalID: journalID)
    }

    public static func parseDelta(_ path: String) throws -> DeltaLocation {
        let parts = try childParts(path, folder: deltaFolder)
        guard parts.count == 2 else { throw invalidPath() }
        let deviceID = try identifier(parts[0])
        let fields = parts[1].split(separator: "-", omittingEmptySubsequences: false)
        guard fields.count == 4, fields[0].count == sequenceWidth, fields[1].count == sequenceWidth,
              fields[0].allSatisfy(\.isNumber), fields[1].allSatisfy(\.isNumber),
              fields[2] == "b" || fields[2] == "d", fields[3].hasSuffix(".json"),
              let fromRevision = Int64(fields[0]), let toRevision = Int64(fields[1]) else { throw invalidPath() }
        let baseline = fields[2] == "b"
        let digest = String(fields[3].dropLast(5))
        guard digest.count == 16, digest.allSatisfy({ $0.isASCII && $0.isHexDigit }) else { throw invalidPath() }
        let expected = try delta(deviceID: deviceID, fromRevision: fromRevision, toRevision: toRevision,
                                 baseline: baseline, contentID: "sha256:" + digest + String(repeating: "0", count: 48))
        guard path == expected else { throw invalidPath() }
        return DeltaLocation(deviceID: deviceID, fromRevision: fromRevision, toRevision: toRevision,
                             baseline: baseline, contentIDPrefix: digest)
    }

    public static func validateFile(_ path: String) throws -> String {
        if (try? parseInbox(path)) != nil || (try? parseAcknowledgement(path)) != nil || (try? parseDelta(path)) != nil {
            return path
        }
        throw invalidPath()
    }

    public static func validateFolder(_ path: String) throws -> String {
        if path == inboxFolder || path == acknowledgementFolder || path == deltaFolder { return path }
        for folder in [inboxFolder, deltaFolder] where path.hasPrefix(folder + "/") {
            let deviceID = String(path.dropFirst(folder.count + 1))
            guard deviceID == (try? identifier(deviceID)) else { throw invalidPath() }
            return path
        }
        throw invalidPath()
    }

    public static func deviceDeltaFolder(deviceID: String) throws -> String {
        "\(deltaFolder)/\(try identifier(deviceID))"
    }

    public struct InboxLocation: Sendable, Equatable {
        public let deviceID: String
        public let sequence: Int64
        public let journalID: String
    }

    public struct AcknowledgementLocation: Sendable, Equatable {
        public let deviceID: String
        public let journalID: String
    }

    public struct DeltaLocation: Sendable, Equatable {
        public let deviceID: String
        public let fromRevision: Int64
        public let toRevision: Int64
        public let baseline: Bool
        public let contentIDPrefix: String
    }

    private static func childParts(_ path: String, folder: String) throws -> [String] {
        guard !path.isEmpty, path.utf8.count <= maxPathBytes, !path.contains("\\"),
              path.hasPrefix(folder + "/") else { throw invalidPath() }
        return path.dropFirst(folder.count + 1).split(separator: "/", omittingEmptySubsequences: false).map(String.init)
    }

    private static func identifier(_ value: String) throws -> String {
        let bytes = Array(value.utf8)
        guard !bytes.isEmpty, bytes.count <= RelayWire.maxIDLength,
              isAlphaNumeric(bytes[0]),
              bytes.dropFirst().allSatisfy({ isAlphaNumeric($0) || $0 == 45 || $0 == 46 || $0 == 95 }) else {
            throw invalidPath()
        }
        return value
    }

    private static func isAlphaNumeric(_ byte: UInt8) -> Bool {
        (48...57).contains(byte) || (65...90).contains(byte) || (97...122).contains(byte)
    }

    private static func validateSequence(_ value: Int64) throws {
        guard value >= 1 else { throw invalidPath() }
    }

    private static func validateRevision(_ value: Int64) throws {
        guard value >= 0 else { throw invalidPath() }
    }

    private static func padded(_ value: Int64) -> String {
        String(format: "%0\(sequenceWidth)d", value)
    }

    private static func invalidPath() -> RelayError {
        RelayError.validation("relay path is not canonical", code: "invalid_relay_path")
    }
}

public enum RelayURLPolicy {
    public enum URLKind: Sendable {
        case oauth
        case graph
        case uploadSession
        case downloadRedirect
        case verification
    }

    public static let authority = "https://login.microsoftonline.com/common/oauth2/v2.0"
    public static let graphBase = "https://graph.microsoft.com/v1.0"
    public static let uploadHostSuffixes = [".1drv.com", ".onedrive.com", ".sharepoint.com"]
    public static let downloadHostSuffix = ".files.1drv.com"

    public static func validate(_ text: String, kind: URLKind,
                                listingFolder: String? = nil, pageSize: Int? = nil) throws -> URL {
        guard !text.isEmpty, text.utf8.count <= 8192,
              !text.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }),
              let components = URLComponents(string: text), let url = components.url else {
            throw RelayError.validation("remote connection is invalid", code: "untrusted_redirect")
        }
        guard components.scheme?.lowercased() == "https", let host = components.host?.lowercased(),
              components.user == nil, components.fragment == nil,
              components.port == nil || components.port == 443, validHost(host) else {
            throw RelayError.validation("remote connection is not secure", code: "untrusted_redirect")
        }
        switch kind {
        case .oauth:
            guard host == "login.microsoftonline.com", components.path.hasPrefix("/common/oauth2/v2.0/") else {
                throw RelayError.validation("sign-in connection is not trusted", code: "untrusted_redirect")
            }
        case .graph:
            guard host == "graph.microsoft.com", components.path.hasPrefix("/v1.0/") else {
                throw RelayError.validation("sync connection is not trusted", code: "untrusted_redirect")
            }
        case .uploadSession:
            guard uploadHostSuffixes.contains(where: { host.hasSuffix($0) && host.count > $0.count }) else {
                throw RelayError.validation("upload connection is not trusted", code: "untrusted_redirect")
            }
        case .downloadRedirect:
            guard host == String(downloadHostSuffix.dropFirst()) || host.hasSuffix(downloadHostSuffix) else {
                throw RelayError.validation("download connection is not trusted", code: "untrusted_redirect")
            }
        case .verification:
            guard host == "microsoft.com" || host.hasSuffix(".microsoft.com") else {
                throw RelayError.validation("verification connection is not trusted", code: "untrusted_redirect")
            }
        }
        if let listingFolder {
            let folder = try RelayPaths.validateFolder(listingFolder)
            guard components.percentEncodedPath == graphPath(folder, operation: "children") else {
                throw RelayError.validation("listing cursor belongs to another folder", code: "invalid_response")
            }
            let items = components.queryItems ?? []
            let names = Set(items.map(\.name))
            guard names.isSubset(of: ["$select", "$orderby", "$top", "$skiptoken"]),
                  names.count == items.count,
                  items.first(where: { $0.name == "$orderby" })?.value == "name asc",
                  items.first(where: { $0.name == "$top" })?.value == String(pageSize ?? RelayPaths.maxPageSize),
                  items.first(where: { $0.name == "$select" })?.value == nil
                    || items.first(where: { $0.name == "$select" })?.value == graphSelect else {
                throw RelayError.validation("listing cursor ordering or page size is invalid", code: "invalid_response")
            }
        }
        return url
    }

    public static let graphSelect = "id,name,size,lastModifiedDateTime,file,folder"

    public static func graphURL(relativePath: String, operation: String) throws -> URL {
        let path = try relativePath(relativePath)
        guard ["content", "children", "createUploadSession"].contains(operation) else {
            throw RelayError.validation("unsupported Graph operation", code: "invalid_response")
        }
        return try validate(graphBase + "/me/drive/root:/" + encodedPath(path) + ":/" + operation, kind: .graph)
    }

    public static func childrenURL(folder: String, pageSize: Int) throws -> URL {
        guard (1...RelayPaths.maxPageSize).contains(pageSize) else {
            throw RelayError.validation("page size is outside the supported range", code: "size_limit")
        }
        _ = try RelayPaths.validateFolder(folder)
        var components = try URLComponents(url: graphURL(relativePath: folder, operation: "children"),
                                           resolvingAgainstBaseURL: false)
        components.queryItems = [
            URLQueryItem(name: "$select", value: graphSelect),
            URLQueryItem(name: "$orderby", value: "name asc"),
            URLQueryItem(name: "$top", value: String(pageSize)),
        ]
        guard let url = components.url else { throw RelayError.validation("sync connection is invalid", code: "invalid_response") }
        return try validate(url.absoluteString, kind: .graph)
    }

    public static func oauthURL(_ endpoint: String) throws -> URL {
        guard endpoint == "devicecode" || endpoint == "token" else {
            throw RelayError.validation("unsupported OAuth endpoint", code: "invalid_response")
        }
        return try validate(authority + "/" + endpoint, kind: .oauth)
    }

    private static func graphPath(_ path: String, operation: String) -> String {
        "/v1.0/me/drive/root:/" + encodedPath(path) + ":/" + operation
    }

    private static func encodedPath(_ path: String) -> String {
        path.split(separator: "/").map { part in
            String(part.utf8.map { byte -> String in
                if (65...90).contains(byte) || (97...122).contains(byte) || (48...57).contains(byte)
                    || [-45, 46, 95, 126].contains(byte) { return String(UnicodeScalar(byte)) }
                return String(format: "%%%02X", byte)
            }.joined())
        }.joined(separator: "/")
    }

    private static func relativePath(_ path: String) throws -> String {
        guard !path.isEmpty, path.utf8.count <= RelayPaths.maxPathBytes, !path.hasPrefix("/"), !path.contains("\\"),
              !path.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }) else {
            throw RelayError.validation("relative Graph path is invalid", code: "invalid_relay_path")
        }
        let parts = path.split(separator: "/", omittingEmptySubsequences: false)
        guard !parts.isEmpty, parts.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }) else {
            throw RelayError.validation("relative Graph path is invalid", code: "invalid_relay_path")
        }
        return path
    }

    private static func validHost(_ host: String) -> Bool {
        guard !host.isEmpty, host.utf8.count <= 253 else { return false }
        return host.split(separator: ".", omittingEmptySubsequences: false).allSatisfy { label in
            guard !label.isEmpty, label.count <= 63, !label.hasPrefix("-"), !label.hasSuffix("-") else { return false }
            return label.unicodeScalars.allSatisfy { scalar in
                (48...57).contains(scalar.value) || (65...90).contains(scalar.value)
                    || (97...122).contains(scalar.value) || scalar.value == 45
            }
        }
    }
}

public struct RelayJournalWrapper: Sendable {
    public let envelope: DeviceEnvelope
    public let journal: Journal

    public init(envelope: DeviceEnvelope, journal: Journal) throws {
        guard journal.deviceID == envelope.deviceID, journal.envelopeID == try envelope.contentID else {
            throw RelayError.integrity("journal wrapper binding is invalid", code: "journal_binding_mismatch")
        }
        self.envelope = envelope
        self.journal = journal
    }

    public var json: RelayJSON {
        .object(["schema_version": .int(RelayWire.schemaVersion), "envelope": envelope.json, "journal": journal.json])
    }

    public func canonicalData() throws -> Data { try json.canonicalData(maxBytes: RelayWire.maxMessageBytes) }

    public static func decode(_ data: Data, expectedPath: String, secret: Data,
                              deviceID: String, userID: String, keyID: String,
                              revocation: RevocationState, now: Int64) throws -> RelayJournalWrapper {
        let value = try RelayJSON.parse(data, maxBytes: RelayWire.maxMessageBytes)
        guard data == try value.canonicalData(maxBytes: RelayWire.maxMessageBytes) else {
            throw RelayError.validation("journal wrapper is not canonical JSON")
        }
        let object = try RelayValidation.object(value, name: "journal wrapper", maxBytes: RelayWire.maxMessageBytes)
        try RelayValidation.fields(object, required: ["schema_version", "envelope", "journal"])
        guard case .integer(let version) = object["schema_version"]!, version == String(RelayWire.schemaVersion) else {
            throw RelayError.validation("unsupported journal wrapper schema")
        }
        let location = try RelayPaths.parseInbox(expectedPath)
        let envelope = try DeviceEnvelope(json: object["envelope"]!)
        let journal = try Journal(json: object["journal"]!)
        let wrapper = try RelayJournalWrapper(envelope: envelope, journal: journal)
        guard location.deviceID == deviceID, location.sequence == journal.sequence, location.journalID == journal.journalID,
              envelope.deviceID == deviceID, envelope.userID == userID, envelope.keyID == keyID else {
            throw RelayError.integrity("journal wrapper path or identity binding is invalid", code: "path_content_mismatch")
        }
        try envelope.verify(with: secret, revocation: revocation, now: now)
        try journal.verify(envelope: envelope, secret: secret)
        return wrapper
    }
}

public enum RelayReceiptDecoder {
    public static func terminalStatus(_ receipt: JournalReceipt) -> String {
        let failures = receipt.acknowledgements.map(\.status).filter { $0 != "applied" && $0 != "duplicate" }
        for status in ["conflict", "quarantined", "rejected"] where failures.contains(status) { return status }
        return failures.isEmpty ? "applied" : "rejected"
    }

    public static func decode(_ data: Data, wrapper: RelayJournalWrapper,
                              ackKeys: [RelayACKKey], now: Int64) throws -> JournalReceipt {
        let value = try RelayJSON.parse(data, maxBytes: RelayWire.maxMessageBytes)
        guard data == try value.canonicalData(maxBytes: RelayWire.maxMessageBytes) else {
            throw RelayError.validation("journal receipt is not canonical JSON")
        }
        let receipt = try JournalReceipt(json: value)
        guard receipt.deviceID == wrapper.envelope.deviceID, receipt.journalID == wrapper.journal.journalID,
              receipt.sequence == wrapper.journal.sequence,
              receipt.acknowledgements.count == wrapper.journal.entries.count else {
            throw RelayError.integrity("journal receipt binding or count is invalid", code: "receipt_binding_mismatch")
        }
        let current = try RelayValidation.unixSecondsValue(now, "now")
        for (index, acknowledgement) in receipt.acknowledgements.enumerated() {
            let entry = wrapper.journal.entries[index]
            guard let key = ackKeys.first(where: { $0.keyID == acknowledgement.ackKeyID }) else {
                throw RelayError.authentication("acknowledgement key is unknown", code: "unknown_ack_key")
            }
            try acknowledgement.verifyDevice(secret: key.secret, deviceID: wrapper.envelope.deviceID,
                                             ackKeyID: key.keyID, expiresAt: key.expiresAt)
            let signedAt = try RelayValidation.timestampSeconds(acknowledgement.timestamp)
            guard signedAt >= key.issuedAt, signedAt <= current + 300,
                  acknowledgement.journalID == wrapper.journal.journalID,
                  acknowledgement.sequence == wrapper.journal.sequence,
                  acknowledgement.entryID == entry.entryID, acknowledgement.requestID == try entry.requestID else {
                throw RelayError.integrity("journal receipt entry binding is invalid", code: "receipt_binding_mismatch")
            }
        }
        return receipt
    }
}

public enum RelayDeltaDecoder {
    public static func decode(_ data: Data, expectedPath: String, secret: Data,
                              deviceID: String, userID: String, ackKey: RelayACKKey,
                              now: Int64) throws -> DeviceDeltaBatch {
        let value = try RelayJSON.parse(data, maxBytes: RelayWire.maxMessageBytes)
        guard data == try value.canonicalData(maxBytes: RelayWire.maxMessageBytes) else {
            throw RelayError.validation("delta is not canonical JSON")
        }
        let location = try RelayPaths.parseDelta(expectedPath)
        let batch = try DeviceDeltaBatch(json: value)
        try batch.verify(secret: secret, deviceID: deviceID, userID: userID,
                         ackKeyID: ackKey.keyID, expiresAt: ackKey.expiresAt)
        let contentID = try batch.contentID
        let signedAt = try RelayValidation.timestampSeconds(batch.timestamp)
        let current = try RelayValidation.unixSecondsValue(now, "now")
        guard location.deviceID == deviceID, location.fromRevision == batch.fromRevision,
              location.toRevision == batch.toRevision, location.baseline == batch.baseline,
              contentID.hasPrefix("sha256:" + location.contentIDPrefix),
              batch.ackKeyID == ackKey.keyID, batch.issuedAt == ackKey.issuedAt,
              batch.expiresAt == ackKey.expiresAt, signedAt >= ackKey.issuedAt,
              signedAt <= current + 300, current < ackKey.expiresAt else {
            throw RelayError.integrity("delta path, identity, or key binding is invalid", code: "delta_key_binding_mismatch")
        }
        return batch
    }
}

/// Exact create-only projection. Non-empty native fields outside v1 make the mutation
/// ineligible; they are never silently discarded to make a payload fit.
public enum RelayMutationProjection {
    public struct Projection: Sendable {
        public let entity: String
        public let payload: [String: RelayJSON]
    }

    private static let endpointEntities = [
        "/api/students": "student", "/api/enrollments": "enrollment",
        "/api/payments": "payment", "/api/billing": "billing",
    ]
    private static let ignorableNativeFields: [String: Set<String>] = [
        "student": ["mother_name", "temporary_address", "citizenship", "dob", "blood_group", "medical_notes",
                    "package_name", "admission_amount", "discount_amount", "final_amount", "advance_amount",
                    "guardian", "emergency_contact", "custom_bill_no", "status", "course_id", "photo_base64"],
        "enrollment": ["end_date", "status", "deposit"],
        "payment": ["custom_bill_no", "invoice_no", "notes"],
        "billing": ["additional", "custom_bill_no", "notes", "package_name", "course_id", "advance_amount", "paid"],
    ]

    public static func project(_ mutation: QueuedMutation) -> Projection? {
        guard mutation.method == "POST", mutation.path.utf8.count <= 1024,
              let components = URLComponents(string: mutation.path), components.query == nil,
              components.fragment == nil, let entity = endpointEntities[components.path] else { return nil }
        let body = mutation.bodyData ?? Data()
        guard body.count <= RelayWire.maxPayloadBytes,
              let value = try? RelayJSON.parse(body, maxBytes: RelayWire.maxPayloadBytes),
              let object = value.objectValue else { return nil }
        for (name, raw) in object where !RelayPayloads.schemas[entity]!.keys.contains(name) {
            guard ignorableNativeFields[entity]?.contains(name) == true, isNoOp(raw) else { return nil }
        }
        var projected: [String: RelayJSON] = [:]
        for (name, raw) in object where RelayPayloads.schemas[entity]?.keys.contains(name) == true {
            if raw == .null { continue }
            let rule = RelayPayloads.schemas[entity]![name]!
            do {
                switch rule.kind {
                case .id:
                    if case .integer = raw { projected[name] = raw }
                    else if case .number(let number) = raw, number.isFinite, number == number.rounded(),
                            number >= 1, number <= Double(RelayWire.maxDatabaseID) {
                        projected[name] = .int(Int(number))
                    } else { return nil }
                case .money, .positiveMoney:
                    projected[name] = .string(try money(raw))
                case .text, .identifier:
                    if case .string(let text) = raw, text.isEmpty {
                        guard !rule.required else { return nil }
                    } else { projected[name] = raw }
                case .date:
                    projected[name] = raw
                }
            } catch { return nil }
        }
        guard let payload = try? RelayPayloads.validate(entity: entity, payload: projected) else { return nil }
        return Projection(entity: entity, payload: payload)
    }

    private static func money(_ raw: RelayJSON) throws -> String {
        let decimal: Decimal
        switch raw {
        case .integer(let token): guard let parsed = Decimal(string: token) else { throw RelayError.validation("invalid money") }; decimal = parsed
        case .number(let number):
            guard number.isFinite, let parsed = Decimal(string: String(number), locale: Locale(identifier: "en_US_POSIX")) else {
                throw RelayError.validation("invalid money")
            }
            decimal = parsed
        case .string(let token):
            let cleaned = token.replacingOccurrences(of: ",", with: "")
            guard let parsed = Decimal(string: cleaned, locale: Locale(identifier: "en_US_POSIX")) else {
                throw RelayError.validation("invalid money")
            }
            decimal = parsed
        default: throw RelayError.validation("invalid money")
        }
        guard decimal >= 0, decimal <= Decimal(string: "999999999999.99") else { throw RelayError.validation("invalid money") }
        var rounded = Decimal()
        var source = decimal
        NSDecimalRound(&rounded, &source, 2, .plain)
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.numberStyle = .decimal
        formatter.usesGroupingSeparator = false
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        guard let text = formatter.string(from: NSDecimalNumber(decimal: rounded)),
              let validated = try? RelayValidation.moneyValue(text, "money") else {
            throw RelayError.validation("invalid money")
        }
        return validated
    }

    private static func isNoOp(_ value: RelayJSON) -> Bool {
        switch value {
        case .null: return true
        case .string(let text): return text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        case .bool(let value): return !value
        case .integer(let token): return token == "0"
        case .number(let value): return value.isFinite && value == 0
        case .array(let values): return values.isEmpty
        case .object(let values): return values.isEmpty
        }
    }
}

public enum RelayIdentityScope {
    public static func account(_ fence: String, purpose: String) -> String {
        let digest = SHA256.hash(data: Data((purpose + "\0" + fence).utf8))
        return purpose + "-" + RelayWire.hexString(digest)
    }
}
