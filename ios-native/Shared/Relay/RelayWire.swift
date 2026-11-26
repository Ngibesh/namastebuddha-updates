import CryptoKit
import Foundation

/// Stable machine-readable relay failures. Messages never contain secrets.
public struct RelayError: Error, Equatable, Sendable {
    public let code: String
    public let message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }

    public static func validation(_ message: String) -> RelayError {
        RelayError(code: "validation_error", message: message)
    }

    public static func integrity(_ message: String, code: String = "integrity_error") -> RelayError {
        RelayError(code: code, message: message)
    }

    public static func authentication(_ message: String, code: String = "authentication_error") -> RelayError {
        RelayError(code: code, message: message)
    }

    public static func authorization(_ message: String, code: String = "authorization_error") -> RelayError {
        RelayError(code: code, message: message)
    }

    public static func conflict(_ message: String, code: String = "conflict") -> RelayError {
        RelayError(code: code, message: message)
    }
}

extension RelayError: LocalizedError {
    public var errorDescription: String? { message }
}

/// Deterministic wire primitives shared by every relay model.
public enum RelayWire {
    public static let schemaVersion = 1
    public static let maxMessageBytes = 512 * 1024
    public static let maxEnvelopeBytes = 16 * 1024
    public static let maxPayloadBytes = 16 * 1024
    public static let maxJournalEntries = 100
    public static let maxJSONDepth = 8
    public static let maxIDLength = 128
    public static let maxTextLength = 256
    public static let maxDatabaseID = 2_147_483_647
    public static let minSecretBytes = 32
    public static let maxSecretBytes = 256
    public static let maxDeltaChanges = 100
    public static let maxUnixSeconds: Int64 = 253_402_300_799
    public static let maxInt64 = Int64.max

    // The trailing NUL bytes are part of each HMAC domain, not separators.
    public static let envelopeDomain = Data("onedrive-relay/envelope/v1\0".utf8)
    public static let journalDomain = Data("onedrive-relay/journal/v1\0".utf8)
    public static let acknowledgementDomain = Data("onedrive-relay/acknowledgement/v1\0".utf8)
    public static let deltaDomain = Data("onedrive-relay/delta/v1\0".utf8)

    public static let createEntities: Set<String> = ["student", "enrollment", "payment", "billing"]
    public static let acknowledgementStatuses: Set<String> = [
        "applied", "duplicate", "conflict", "quarantined", "rejected",
    ]
    public static let deltaEntities: Set<String> = ["student", "enrollment", "payment", "billing"]
    public static let deltaOperations: Set<String> = ["create", "update", "delete", "snapshot"]

    public static func canonicalData(
        _ value: RelayJSON,
        maxBytes: Int = maxMessageBytes
    ) throws -> Data {
        try value.canonicalData(maxBytes: maxBytes)
    }

    public static func utcTimestamp(_ seconds: Int64) throws -> String {
        try RelayValidation.utcTimestamp(seconds)
    }

    public static func contentID(
        _ value: RelayJSON,
        maxBytes: Int = maxMessageBytes
    ) throws -> String {
        "sha256:" + hexString(SHA256.hash(data: try canonicalData(value, maxBytes: maxBytes)))
    }

    public static func sign(
        secret: Data,
        domain: Data,
        value: RelayJSON,
        maxBytes: Int = maxMessageBytes
    ) throws -> String {
        let key = try validatedSecret(secret, name: "secret")
        var message = domain
        message.append(try canonicalData(value, maxBytes: maxBytes))
        let code = HMAC<SHA256>.authenticationCode(for: message, using: key)
        return hexString(code)
    }

    public static func verify(
        secret: Data,
        domain: Data,
        value: RelayJSON,
        signature: String,
        maxBytes: Int = maxMessageBytes
    ) throws {
        let key = try validatedSecret(secret, name: "secret")
        guard !signature.isEmpty else {
            throw RelayError.authentication("relay object is unsigned", code: "invalid_signature")
        }
        guard RelayValidation.isSignature(signature),
              let supplied = dataFromHex(signature), supplied.count == 32 else {
            throw RelayError.authentication("relay signature is invalid", code: "invalid_signature")
        }
        var message = domain
        message.append(try canonicalData(value, maxBytes: maxBytes))
        guard HMAC<SHA256>.isValidAuthenticationCode(supplied, authenticating: message, using: key) else {
            throw RelayError.authentication("relay signature is invalid", code: "invalid_signature")
        }
    }

    public static func validatedSecret(_ secret: Data, name: String = "secret") throws -> SymmetricKey {
        guard secret.count >= minSecretBytes && secret.count <= maxSecretBytes else {
            throw RelayError.authentication(
                "\(name) must be \(minSecretBytes) to \(maxSecretBytes) bytes",
                code: "invalid_secret"
            )
        }
        return SymmetricKey(data: secret)
    }

    public static func hexString<Bytes: Sequence>(_ bytes: Bytes) -> String where Bytes.Element == UInt8 {
        bytes.map { String(format: "%02x", $0) }.joined()
    }

    static func dataFromHex(_ text: String) -> Data? {
        let bytes = Array(text.utf8)
        guard bytes.count % 2 == 0 else { return nil }
        var output = Data(capacity: bytes.count / 2)
        var index = 0
        while index < bytes.count {
            guard let high = hexNibble(bytes[index]), let low = hexNibble(bytes[index + 1]) else {
                return nil
            }
            output.append((high << 4) | low)
            index += 2
        }
        return output
    }

    private static func hexNibble(_ byte: UInt8) -> UInt8? {
        switch byte {
        case 48...57: return byte - 48
        case 65...70: return byte - 65 + 10
        case 97...102: return byte - 97 + 10
        default: return nil
        }
    }
}
