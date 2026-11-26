import Foundation
import Security

/// Device-only Keychain storage for OAuth tokens and relay enrollment material.
/// Accounts are scoped by a SHA-256 identity fence, never by a raw username or origin.
public final class OneDriveKeychainStore: @unchecked Sendable {
    public static let shared = OneDriveKeychainStore()
    private let service = "com.namastebuddha.ios"
    private let maximumBytes = 64 * 1024

    private init() {}

    public func read(_ purpose: String, fence: IdentityFence) throws -> Data? {
        try read(account: RelayIdentityScope.account(fence.encoded, purpose: purpose))
    }

    public func write(_ data: Data, purpose: String, fence: IdentityFence) throws {
        try write(data, account: RelayIdentityScope.account(fence.encoded, purpose: purpose))
    }

    public func delete(_ purpose: String, fence: IdentityFence) throws {
        try delete(account: RelayIdentityScope.account(fence.encoded, purpose: purpose))
    }

    public func enrollment(_ fence: IdentityFence) throws -> RelayEnrollment? {
        guard let data = try read("relay-enrollment-v1", fence: fence) else { return nil }
        do { return try JSONDecoder().decode(RelayEnrollment.self, from: data) }
        catch { throw KeychainError.invalidData }
    }

    public func write(_ enrollment: RelayEnrollment, fence: IdentityFence) throws {
        try write(JSONEncoder().encode(enrollment), purpose: "relay-enrollment-v1", fence: fence)
    }

    private func read(account: String) throws -> Data? {
        var query = baseQuery(account: account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw KeychainError.readFailed(status) }
        guard let data = result as? Data, !data.isEmpty, data.count <= maximumBytes else {
            throw KeychainError.invalidData
        }
        return data
    }

    private func write(_ data: Data, account: String) throws {
        guard !data.isEmpty, data.count <= maximumBytes else { throw KeychainError.invalidData }
        var query = baseQuery(account: account)
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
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

    private func delete(account: String) throws {
        let status = SecItemDelete(baseQuery(account: account) as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw KeychainError.writeFailed(status)
        }
    }

    private func baseQuery(account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
        ]
    }
}
