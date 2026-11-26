import Foundation

public struct RelayHTTPResponse: Sendable {
    public let status: Int
    public let data: Data
    public let headers: [String: String]

    public func header(_ name: String) -> String? { headers[name.lowercased()] }
}

/// Streaming, redirect-refusing HTTP for OAuth and Graph. Every byte and header bound is
/// enforced while URLSession delivers data, before a response is handed to a caller.
public final class RelayHTTPClient: NSObject, @unchecked Sendable {
    public static let shared = RelayHTTPClient()
    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 90
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.httpMaximumConnectionsPerHost = 4
        configuration.waitsForConnectivity = false
        // System TLS validation remains mandatory; no authentication challenge delegate is used.
        return URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }()
    private let lock = NSLock()
    private var boxes: [URLSessionTask: RelayResponseBox] = [:]

    private override init() { super.init() }

    public func perform(_ request: URLRequest, kind: RelayURLPolicy.URLKind,
                        maximumBytes: Int = RelayPaths.maxFileBytes,
                        allowRedirectResponse: Bool = false) async throws -> RelayHTTPResponse {
        guard (1...(16 * 1024 * 1024)).contains(maximumBytes), let url = request.url else {
            throw RelayError.validation("HTTP response bound is invalid", code: "size_limit")
        }
        _ = try RelayURLPolicy.validate(url.absoluteString, kind: kind)
        guard request.httpBody?.count ?? 0 <= 1024 * 1024 else {
            throw RelayError.validation("HTTP request exceeds the byte limit", code: "size_limit")
        }
        guard kind != .uploadSession || request.value(forHTTPHeaderField: "Authorization") == nil else {
            throw RelayError.authentication("a preauthorized upload must not carry a Graph token", code: "invalid_token")
        }
        let box = RelayResponseBox(maximumBytes: maximumBytes, allowRedirectResponse: allowRedirectResponse)
        let task = session.dataTask(with: request)
        lock.lock()
        boxes[task] = box
        lock.unlock()
        let result = await withCheckedContinuation { continuation in
            box.setCompletion(continuation)
            task.resume()
        }
        lock.lock()
        boxes[task] = nil
        lock.unlock()
        let (response, data, error) = result
        if let error {
            if error is CancellationError || (error as? URLError)?.code == .cancelled { throw CancellationError() }
            throw RelayError.validation("OneDrive network request failed", code: "network_error")
        }
        guard let http = response as? HTTPURLResponse else {
            throw RelayError.validation("OneDrive returned a non-HTTP response", code: "invalid_response")
        }
        guard data.count <= maximumBytes else {
            throw RelayError.validation("OneDrive response exceeds the byte limit", code: "size_limit")
        }
        let headers = http.allHeaderFields.reduce(into: [String: String]()) { result, item in
            result[String(describing: item.key).lowercased()] = String(describing: item.value)
        }
        guard headers.count <= 100, headers.values.allSatisfy({ $0.utf8.count <= 32 * 1024 }) else {
            throw RelayError.validation("OneDrive response headers exceed the supported bounds", code: "size_limit")
        }
        return RelayHTTPResponse(status: http.statusCode, data: data, headers: headers)
    }
}

private final class RelayResponseBox: @unchecked Sendable {
    let maximumBytes: Int
    private let allowRedirectResponse: Bool
    private let lock = NSLock()
    private var response: URLResponse?
    private var data = Data()
    private var sessionError: Error?
    private var redirected = false
    private var tooLarge = false
    private var continuation: CheckedContinuation<(URLResponse?, Data, Error?), Never>?

    init(maximumBytes: Int, allowRedirectResponse: Bool) {
        self.maximumBytes = maximumBytes
        self.allowRedirectResponse = allowRedirectResponse
    }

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

    func append(_ chunk: Data) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        data.append(chunk)
        return data.count <= maximumBytes
    }

    func refuseRedirect() {
        lock.lock()
        redirected = !allowRedirectResponse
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
            if redirected { return (response, data, RelayError.validation("OneDrive redirect was refused", code: "untrusted_redirect")) }
            if tooLarge || data.count > maximumBytes {
                return (response, data, RelayError.validation("OneDrive response exceeds the byte limit", code: "size_limit"))
            }
            return (response, data, sessionError)
        }()
        let continuation = self.continuation
        self.continuation = nil
        lock.unlock()
        continuation?.resume(returning: value)
        return value
    }
}

extension RelayHTTPClient: URLSessionDataDelegate {
    public func urlSession(_ session: URLSession, dataTask: URLSessionDataTask,
                           didReceive response: URLResponse,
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
        // URLSession never follows a redirect itself. The sole manual-redirect caller
        // validates Location and constructs a fresh request without Authorization.
        completionHandler(nil)
    }
}
