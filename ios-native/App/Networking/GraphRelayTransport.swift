import CryptoKit
import Foundation

public struct GraphRemoteFile: Sendable, Equatable {
    public let id: String?
    public let name: String
    public let path: String
    public let size: Int64?
    public let isFolder: Bool
}

public struct GraphRemotePage: Sendable, Equatable {
    public let items: [GraphRemoteFile]
    public let nextCursor: String?
}

public protocol RelayFileTransport: Sendable {
    func ensureLayout() async throws
    func putImmutable(_ path: String, payload: Data) async throws
    func get(_ path: String) async throws -> Data
    func listPage(_ folder: String, cursor: String?, pageSize: Int) async throws -> GraphRemotePage
}

/// Bounded Microsoft Graph adapter for immutable relay evidence. Graph requests alone
/// receive a bearer token; preauthorized upload and redirected download requests never do.
public actor GraphRelayTransport: RelayFileTransport {
    private let fence: IdentityFence
    private let tokens: OneDriveTokenManager
    private let http = RelayHTTPClient.shared
    private var prepared = false

    public init(fence: IdentityFence, tokens: OneDriveTokenManager = .shared) {
        self.fence = fence
        self.tokens = tokens
    }

    public func ensureLayout() async throws {
        guard !prepared else { return }
        let folders = [
            "Namaste Buddha ERP",
            "Namaste Buddha ERP/DEVICE_RELAY",
            RelayPaths.root,
            RelayPaths.inboxFolder,
            RelayPaths.acknowledgementFolder,
            RelayPaths.deltaFolder,
        ]
        for folder in folders {
            if try await folderExists(folder) { continue }
            let components = folder.split(separator: "/")
            guard let component = components.last else {
                throw RelayError.validation("OneDrive relay folder is invalid", code: "invalid_response")
            }
            let name = String(component)
            let parent = components.count > 1 ? components.dropLast().joined(separator: "/") : ""
            try await createFolder(parent: parent, name: name)
            guard try await folderExists(folder) else {
                throw RelayError.validation("OneDrive relay folder could not be created", code: "not_found")
            }
        }
        prepared = true
    }

    public func putImmutable(_ path: String, payload: Data) async throws {
        _ = try RelayPaths.validateFile(path)
        guard !payload.isEmpty, payload.count <= RelayPaths.maxFileBytes else {
            throw RelayError.validation("relay file is empty or exceeds 512 KiB", code: "size_limit")
        }
        try await ensureLayout()
        guard let component = path.split(separator: "/").last else {
            throw RelayError.validation("relay file name is invalid", code: "invalid_relay_path")
        }
        let name = String(component)
        let sessionBody = try RelayJSON.object([
            "item": .object([
                "@microsoft.graph.conflictBehavior": .string("fail"),
                "name": .string(name),
            ]),
        ]).canonicalData(maxBytes: 4096)
        let uploadURL: URL
        do {
            let response = try await graphJSON(try RelayURLPolicy.graphURL(relativePath: path, operation: "createUploadSession"),
                                               method: "POST", body: sessionBody)
            guard (200..<300).contains(response.status), case .string(let rawURL) = response.data?["uploadUrl"] else {
                throw graphFailure(response.status, fallback: "invalid_response")
            }
            uploadURL = try RelayURLPolicy.validate(rawURL, kind: .uploadSession)
        } catch let error as RelayError where error.code == "conflict" {
            try await verifyConflictBytes(path, payload: payload)
            return
        }
        var upload = URLRequest(url: uploadURL, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        upload.httpMethod = "PUT"
        upload.httpBody = payload
        upload.timeoutInterval = 60
        upload.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        upload.setValue("bytes 0-\(payload.count - 1)/\(payload.count)", forHTTPHeaderField: "Content-Range")
        upload.setValue(String(payload.count), forHTTPHeaderField: "Content-Length")
        let uploaded = try await http.perform(upload, kind: .uploadSession, maximumBytes: RelayPaths.maxFileBytes)
        guard (200...201).contains(uploaded.status) else {
            if uploaded.status == 409 || uploaded.status == 412 {
                try await verifyConflictBytes(path, payload: payload)
                return
            }
            throw graphFailure(uploaded.status, fallback: "incomplete_upload")
        }
        guard !uploaded.data.isEmpty,
              let value = try? RelayJSON.parse(uploaded.data, maxBytes: RelayPaths.maxFileBytes),
              let object = try? RelayValidation.object(value, name: "uploaded item", maxBytes: RelayPaths.maxFileBytes) else {
            throw RelayError.validation("OneDrive returned invalid uploaded-item metadata", code: "invalid_response")
        }
        if let remoteName = object["name"]?.stringValue, remoteName != name {
            throw RelayError.integrity("uploaded item name does not match the immutable path", code: "path_content_mismatch")
        }
        if let remoteSize = object["size"], remoteSize != .integer(String(payload.count)) {
            throw RelayError.integrity("uploaded item size does not match the immutable bytes", code: "path_content_mismatch")
        }
    }

    public func get(_ path: String) async throws -> Data {
        _ = try RelayPaths.validateFile(path)
        var url = try RelayURLPolicy.graphURL(relativePath: path, operation: "content")
        var token: String? = try await tokens.accessToken(fence: fence)
        var retriedUnauthorized = false
        for redirects in 0...RelayPaths.maxDownloadRedirects {
            var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
            request.httpMethod = "GET"
            request.timeoutInterval = 60
            request.setValue("application/octet-stream", forHTTPHeaderField: "Accept")
            if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
            let response = try await http.perform(request, kind: token == nil ? .downloadRedirect : .graph,
                                                  maximumBytes: RelayPaths.maxFileBytes,
                                                  allowRedirectResponse: true)
            if response.status == 401, token != nil, !retriedUnauthorized {
                try tokens.expireAccessToken(fence: fence)
                token = try await tokens.accessToken(fence: fence)
                retriedUnauthorized = true
                continue
            }
            if [301, 302, 303, 307, 308].contains(response.status) {
                guard redirects < RelayPaths.maxDownloadRedirects,
                      let location = response.header("Location"), location.utf8.count <= 8192 else {
                    throw RelayError.validation("OneDrive download redirect limit was exceeded", code: "redirect_limit")
                }
                url = try RelayURLPolicy.validate(location, kind: .downloadRedirect)
                // A preauthorized CDN URL must never receive Authorization.
                token = nil
                continue
            }
            guard (200..<300).contains(response.status) else { throw graphFailure(response.status) }
            guard !response.data.isEmpty else {
                throw RelayError.validation("OneDrive returned an empty relay file", code: "invalid_response")
            }
            return response.data
        }
        throw RelayError.validation("OneDrive download redirect limit was exceeded", code: "redirect_limit")
    }

    public func listPage(_ folder: String, cursor: String?, pageSize: Int) async throws -> GraphRemotePage {
        _ = try RelayPaths.validateFolder(folder)
        guard (1...RelayPaths.maxPageSize).contains(pageSize) else {
            throw RelayError.validation("Graph page size is outside the supported range", code: "size_limit")
        }
        let url: URL
        if let cursor {
            url = try RelayURLPolicy.validate(cursor, kind: .graph, listingFolder: folder, pageSize: pageSize)
        } else {
            url = try RelayURLPolicy.childrenURL(folder: folder, pageSize: pageSize)
        }
        let response = try await graphJSON(url, method: "GET", body: nil)
        if response.status == 404 && cursor == nil { return GraphRemotePage(items: [], nextCursor: nil) }
        guard (200..<300).contains(response.status), let object = response.data?.objectValue,
              case .array(let values) = object["value"], values.count <= pageSize else {
            throw graphFailure(response.status, fallback: "invalid_response")
        }
        var items: [GraphRemoteFile] = []
        var names = Set<String>()
        for value in values {
            guard let item = value.objectValue, case .string(let name) = item["name"],
                  validName(name), names.insert(name).inserted else {
                throw RelayError.validation("OneDrive returned invalid or duplicate item metadata", code: "invalid_response")
            }
            let path = folder + "/" + name
            let isFolder = item["folder"] != nil && item["folder"] != .null
            if isFolder {
                _ = try RelayPaths.validateFolder(path)
            } else {
                _ = try RelayPaths.validateFile(path)
            }
            let size: Int64?
            if let rawSize = item["size"], rawSize != .null {
                guard case .integer(let token) = rawSize, let parsed = Int64(token), parsed >= 0 else {
                    throw RelayError.validation("OneDrive returned an invalid item size", code: "invalid_response")
                }
                size = parsed
            } else { size = nil }
            let id = item["id"]?.stringValue
            if let id, id.utf8.count > 1024 || id.unicodeScalars.contains(where: { $0.value < 32 }) {
                throw RelayError.validation("OneDrive returned an invalid item ID", code: "invalid_response")
            }
            items.append(GraphRemoteFile(id: id, name: name, path: path, size: size, isFolder: isFolder))
        }
        items.sort { $0.name.unicodeScalars.lexicographicallyPrecedes($1.name.unicodeScalars) }
        let nextCursor: String?
        if let rawNext = object["@odata.nextLink"], rawNext != .null {
            guard case .string(let next) = rawNext else {
                throw RelayError.validation("OneDrive returned an invalid listing cursor", code: "invalid_response")
            }
            _ = try RelayURLPolicy.validate(next, kind: .graph, listingFolder: folder, pageSize: pageSize)
            nextCursor = next
        } else { nextCursor = nil }
        return GraphRemotePage(items: items, nextCursor: nextCursor)
    }

    private func graphJSON(_ url: URL, method: String, body: Data?,
                           retryUnauthorized: Bool = true) async throws -> (status: Int, data: [String: RelayJSON]?) {
        let token = try await tokens.accessToken(fence: fence)
        _ = try RelayURLPolicy.validate(url.absoluteString, kind: .graph)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.httpMethod = method
        request.timeoutInterval = 30
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let response = try await http.perform(request, kind: .graph, maximumBytes: RelayPaths.maxFileBytes)
        if response.status == 401, retryUnauthorized {
            try tokens.expireAccessToken(fence: fence)
            return try await graphJSON(url, method: method, body: body, retryUnauthorized: false)
        }
        guard !response.data.isEmpty, let value = try? RelayJSON.parse(response.data, maxBytes: RelayPaths.maxFileBytes),
              let object = try? RelayValidation.object(value, name: "Graph response", maxBytes: RelayPaths.maxFileBytes) else {
            if (200..<300).contains(response.status) {
                throw RelayError.validation("OneDrive returned invalid JSON", code: "invalid_response")
            }
            return (response.status, nil)
        }
        return (response.status, object)
    }

    private func folderExists(_ folder: String) async throws -> Bool {
        let response = try await graphJSON(try itemURL(folder), method: "GET", body: nil)
        if response.status == 404 { return false }
        guard (200..<300).contains(response.status), let object = response.data,
              object["folder"] != nil && object["folder"] != .null else {
            if (200..<300).contains(response.status) {
                throw RelayError.validation("OneDrive relay path exists but is not a folder", code: "invalid_response")
            }
            throw graphFailure(response.status)
        }
        return true
    }

    private func createFolder(parent: String, name: String) async throws {
        guard validName(name) else { throw RelayError.validation("invalid OneDrive folder name", code: "invalid_response") }
        let url: URL
        if parent.isEmpty {
            url = try RelayURLPolicy.validate(RelayURLPolicy.graphBase + "/me/drive/root/children", kind: .graph)
        } else {
            url = try RelayURLPolicy.childrenURL(folder: parent, pageSize: 1)
        }
        let body = try RelayJSON.object([
            "name": .string(name),
            "folder": .object([:]),
            "@microsoft.graph.conflictBehavior": .string("fail"),
        ]).canonicalData(maxBytes: 4096)
        let response = try await graphJSON(url, method: "POST", body: body)
        guard (200..<299).contains(response.status) || response.status == 409 else {
            throw graphFailure(response.status)
        }
    }

    private func itemURL(_ path: String) throws -> URL {
        let children = try RelayURLPolicy.graphURL(relativePath: path, operation: "children").absoluteString
        let suffix = ":/children"
        guard children.hasSuffix(suffix) else {
            throw RelayError.validation("Graph item path is invalid", code: "invalid_response")
        }
        let item = String(children.dropLast(suffix.count))
        return try RelayURLPolicy.validate(item, kind: .graph)
    }

    private func verifyConflictBytes(_ path: String, payload: Data) async throws {
        let existing = try await get(path)
        guard constantTimeEqual(SHA256.hash(data: existing), SHA256.hash(data: payload)) else {
            throw RelayError.conflict("remote immutable name already contains different bytes", code: "remote_name_conflict")
        }
    }

    private func constantTimeEqual(_ left: SHA256.Digest, _ right: SHA256.Digest) -> Bool {
        var difference: UInt8 = 0
        for (leftByte, rightByte) in zip(left, right) { difference |= leftByte ^ rightByte }
        return difference == 0
    }

    private func validName(_ name: String) -> Bool {
        guard !name.isEmpty, name.utf8.count <= 255, name != ".", name != "..",
              !name.contains("/"), !name.contains("\\"),
              !name.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }) else { return false }
        return true
    }

    private func graphFailure(_ status: Int, fallback: String = "http_error") -> RelayError {
        let code: String
        switch status {
        case 401, 403: code = "unauthorized"
        case 404: code = "not_found"
        case 409, 412: code = "conflict"
        case 429: code = "rate_limited"
        default: code = status >= 500 ? "server_error" : fallback
        }
        return RelayError.validation("OneDrive Graph request failed with HTTP \(status)", code: code)
    }
}
