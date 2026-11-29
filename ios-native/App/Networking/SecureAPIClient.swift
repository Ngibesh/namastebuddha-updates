import Foundation

public enum APIError: Error, LocalizedError, Sendable {
    case invalidOrigin
    case invalidResponse
    case redirectRefused
    case responseTooLarge
    case http(status: Int, message: String)
    case offline
    case decoding

    public var errorDescription: String? {
        switch self {
        case .invalidOrigin: return "This connection is not permitted by the native security policy."
        case .invalidResponse: return "The response was not valid."
        case .redirectRefused: return "The request was refused for security."
        case .responseTooLarge: return "The response exceeded the allowed size."
        case .http(let status, _): return "Request could not be completed (\(status))."
        case .offline: return "No verified connection is available."
        case .decoding: return "The response format is not supported."
        }
    }
}

public struct InstructorReference: Decodable, Sendable {
    public let id: Int
    public let name: String

    var jsonValue: JSONValue {
        .object(["id": .number(Double(id)), "name": .string(name)])
    }
}

private struct InstructorReferencesResponse: Decodable {
    let instructors: [InstructorReference]
}

private final class ResponseBox: @unchecked Sendable {
    let maximumBytes: Int
    private let lock = NSLock()
    private var response: URLResponse?
    private var data = Data()
    private var sessionError: Error?
    private var redirected = false
    private var tooLarge = false
    private var continuation: CheckedContinuation<(URLResponse?, Data, Error?), Never>?

    init(maximumBytes: Int) { self.maximumBytes = maximumBytes }

    func receive(_ response: URLResponse) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        self.response = response
        if let expected = response.expectedContentLength, expected > maximumBytes {
            tooLarge = true
            return false
        }
        return true
    }

    func append(_ data: Data) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        self.data.append(data)
        return self.data.count <= maximumBytes
    }

    func refuseRedirect() {
        lock.lock()
        redirected = true
        lock.unlock()
    }

    func finish(error: Error?) {
        lock.lock()
        sessionError = error
        lock.unlock()
    }

    func setCompletion(_ continuation: @escaping CheckedContinuation<(URLResponse?, Data, Error?), Never>) {
        lock.lock()
        self.continuation = continuation
        lock.unlock()
    }

    func result() -> (URLResponse?, Data, Error?) {
        lock.lock()
        let value: (URLResponse?, Data, Error?) = {
            if redirected { return (response, data, APIError.redirectRefused) }
            if tooLarge || data.count > maximumBytes { return (response, data, APIError.responseTooLarge) }
            return (response, data, sessionError)
        }()
        let continuation = self.continuation
        self.continuation = nil
        lock.unlock()
        continuation?.resume(returning: value)
        return value
    }
}

public final class SecureAPIClient: NSObject, @unchecked Sendable {
    public static let shared = SecureAPIClient()
    public static let jsonLimit = 2_000_000
    public static let documentLimit = 12_000_000
    public static let bootstrapURL = "https://namaste-buddha-updates.pages.dev/discovery.json"

    private var userAgent: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "unknown"
        let build = info?["CFBundleVersion"] as? String ?? "0"
        return "NamasteBuddhaNative/\(version) (\(build))"
    }

    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 20
        configuration.timeoutIntervalForResource = 45
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.httpMaximumConnectionsPerHost = 4
        configuration.waitsForConnectivity = false
        // No authentication challenge delegate is implemented: system TLS validation remains mandatory.
        return URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }()
    private let lock = NSLock()
    private var boxes: [URLSessionTask: ResponseBox] = [:]
    private var confirmedLANOrigins: Set<String> = []

    private override init() { super.init() }

    public func updateConfirmedLANOrigins(_ origins: Set<String>) {
        lock.lock()
        confirmedLANOrigins = origins
        lock.unlock()
    }

    private func perform(_ request: URLRequest, maximumBytes: Int) async throws -> (Data, HTTPURLResponse) {
        let box = ResponseBox(maximumBytes: maximumBytes)
        let task = session.dataTask(with: request)
        lock.lock()
        boxes[task] = box
        lock.unlock()
        let result = await withCheckedContinuation { (continuation: CheckedContinuation<(URLResponse?, Data, Error?), Never>) in
            box.setCompletion(continuation)
            task.resume()
        }
        lock.lock()
        boxes[task] = nil
        lock.unlock()
        let (response, data, error) = result
        if let error { throw error }
        guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
        if data.count > maximumBytes { throw APIError.responseTooLarge }
        return (data, http)
    }

    private func url(origin: String, path: String) throws -> URL {
        lock.lock()
        let confirmed = confirmedLANOrigins
        lock.unlock()
        let safePath = MutationDescriptor.isSafeRelativePath(path) || path == "/openapi.json"
        guard OriginPolicy(confirmedLANOrigins: confirmed).permits(origin), safePath,
              let url = URL(string: origin + path) else { throw APIError.invalidOrigin }
        return url
    }

    private func request(origin: String, path: String, method: String, token: String?,
                         idempotencyKey: String?, body: Data?) throws -> URLRequest {
        var request = URLRequest(url: try url(origin: origin, path: path), cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.httpMethod = method
        request.timeoutInterval = 20
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        request.setValue("en-US", forHTTPHeaderField: "Accept-Language")
        if let token, !token.isEmpty { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let idempotencyKey, !idempotencyKey.isEmpty {
            request.setValue(idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        }
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    public func json<T: Decodable>(origin: String, path: String, method: String = "GET", token: String? = nil,
                                   idempotencyKey: String? = nil, body: Data? = nil,
                                   maximumBytes: Int = jsonLimit) async throws -> T {
        let request = try self.request(origin: origin, path: path, method: method, token: token,
                                       idempotencyKey: idempotencyKey, body: body)
        let (data, response) = try await perform(request, maximumBytes: maximumBytes)
        guard (200..<300).contains(response.statusCode) else {
            throw APIError.http(status: response.statusCode, message: APIHTTPResult(status: response.statusCode, data: data).detail)
        }
        guard !data.isEmpty else { throw APIError.invalidResponse }
        do { return try JSONDecoder().decode(T.self, from: data) }
        catch { throw APIError.decoding }
    }

    public func instructorReferences(origin: String, token: String?) async throws -> [InstructorReference] {
        let response: InstructorReferencesResponse = try await json(origin: origin, path: "/api/references/instructors",
                                                                   token: token)
        return response.instructors
    }

    public func raw(origin: String, path: String, method: String = "GET", token: String? = nil,
                    idempotencyKey: String? = nil, body: Data? = nil,
                    maximumBytes: Int = jsonLimit) async throws -> APIHTTPResult {
        let request = try self.request(origin: origin, path: path, method: method, token: token,
                                       idempotencyKey: idempotencyKey, body: body)
        let (data, response) = try await perform(request, maximumBytes: maximumBytes)
        return APIHTTPResult(status: response.statusCode, data: data,
                             headers: Dictionary(uniqueKeysWithValues: response.allHeaderFields.compactMap { key, value in
                                 (String(describing: key).lowercased(), String(describing: value))
                             }))
    }

    public func document(origin: String, path: String, token: String? = nil) async throws -> Data {
        let request = try self.request(origin: origin, path: path, method: "GET", token: token,
                                       idempotencyKey: nil, body: nil)
        let (data, response) = try await perform(request, maximumBytes: documentLimit)
        guard (200..<300).contains(response.statusCode) else {
            throw APIError.http(status: response.statusCode, message: APIHTTPResult(status: response.statusCode, data: data).detail)
        }
        guard !data.isEmpty else { throw APIError.invalidResponse }
        return data
    }

    /// Fetches a previously validated same-origin receipt PDF or signed invoice document.
    public func publicDocument(url: URL, allowedERPOrigin: String) async throws -> Data {
        let confirmed: Set<String> = {
            lock.lock()
            defer { lock.unlock() }
            return confirmedLANOrigins
        }()
        let isReceipt = ReceiptLinkValidator(allowedERPOrigin: allowedERPOrigin,
                                             confirmedLANOrigins: confirmed).validate(url.absoluteString) != nil
        let isInvoice = InvoiceLinkValidator(allowedERPOrigin: allowedERPOrigin,
                                             confirmedLANOrigins: confirmed).validate(url.absoluteString) != nil
        guard isReceipt || isInvoice else { throw APIError.invalidOrigin }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.timeoutInterval = 30
        request.setValue("application/pdf,image/png", forHTTPHeaderField: "Accept")
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        let (data, response) = try await perform(request, maximumBytes: documentLimit)
        guard (200..<300).contains(response.statusCode) else {
            throw APIError.http(status: response.statusCode,
                                message: APIHTTPResult(status: response.statusCode, data: data).detail)
        }
        guard !data.isEmpty else { throw APIError.invalidResponse }
        return data
    }

    public func health(origin: String) async -> Bool {
        do {
            lock.lock()
            let confirmed = confirmedLANOrigins
            lock.unlock()
            let decision = OriginPolicy(confirmedLANOrigins: confirmed).evaluate(origin, source: .lanDiscovery)
            guard decision != .rejected, let url = URL(string: origin + "/health") else { return false }
            var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
            request.timeoutInterval = 5
            request.setValue("application/json", forHTTPHeaderField: "Accept")
            let (data, response) = try await perform(request, maximumBytes: 128_000)
            guard (200..<300).contains(response.statusCode),
                  let object = try? JSONValue.decodeData(data),
                  object["status"]?.stringValue == "ok", object["service"]?.stringValue == "namaste-buddha" else { return false }
            return true
        } catch { return false }
    }

    public func discoveryFeed() async -> [String] {
        guard let url = URL(string: Self.bootstrapURL) else { return [] }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.timeoutInterval = 8
        do {
            let (data, response) = try await perform(request, maximumBytes: 256_000)
            guard (200..<300).contains(response.statusCode), let object = try? JSONValue.decodeData(data) else { return [] }
            var values: [String] = []
            values += object["urls"]?.arrayValue?.compactMap(\.stringValue) ?? []
            values += [object["public"], object["tunnel"]].compactMap { $0?.stringValue }
            return values
        } catch { return [] }
    }
}

extension SecureAPIClient: URLSessionDataDelegate {
    public func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                           completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        lock.lock()
        let box = boxes[dataTask]
        lock.unlock()
        guard let box, box.receive(response) else {
            completionHandler(.cancel)
            return
        }
        completionHandler(.allow)
    }

    public func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock()
        let box = boxes[dataTask]
        lock.unlock()
        if let box, !box.append(data) { dataTask.cancel() }
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let box = boxes[task]
        lock.unlock()
        guard let box else { return }
        box.finish(error: error)
        _ = box.result()
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask,
                           willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                           completionHandler: @escaping (URLRequest?) -> Void) {
        lock.lock()
        let box = boxes[task]
        lock.unlock()
        box?.refuseRedirect()
        completionHandler(nil)
    }
}
