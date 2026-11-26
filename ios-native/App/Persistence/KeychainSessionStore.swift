import Foundation
import Security

public enum KeychainError: Error, LocalizedError {
    case writeFailed(OSStatus)
    case readFailed(OSStatus)
    case invalidData

    public var errorDescription: String? {
        switch self {
        case .writeFailed(let status): return "Keychain write failed (\(status))."
        case .readFailed(let status): return "Keychain read failed (\(status))."
        case .invalidData: return "The saved session is invalid."
        }
    }
}

public final class KeychainSessionStore: @unchecked Sendable {
    public static let shared = KeychainSessionStore()
    private let service = "com.namastebuddha.ios"
    private let account = "bearer-session-v1"

    private init() {}

    public func read() throws -> SessionSnapshot? {
        var query = baseQuery()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw KeychainError.readFailed(status) }
        guard let data = result as? Data,
              let session = try? JSONDecoder().decode(SessionSnapshot.self, from: data) else {
            throw KeychainError.invalidData
        }
        return session
    }

    public func write(_ session: SessionSnapshot) throws {
        let data = try JSONEncoder().encode(session)
        var query = baseQuery()
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        let status = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            query.merge(attributes) { _, new in new }
            let addStatus = SecItemAdd(query as CFDictionary, nil)
            guard addStatus == errSecSuccess else { throw KeychainError.writeFailed(addStatus) }
        } else if status != errSecSuccess {
            throw KeychainError.writeFailed(status)
        }
    }

    public func clear() throws {
        let status = SecItemDelete(baseQuery() as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw KeychainError.writeFailed(status)
        }
    }

    private func baseQuery() -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false
        ]
    }
}
