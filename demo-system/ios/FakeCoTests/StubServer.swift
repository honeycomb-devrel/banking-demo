import Foundation

/// A URLProtocol that answers API requests from a table, so tests run without a server. It records every request
/// with its headers.
final class StubServer: URLProtocol {
    struct Reply {
        var status = 200
        var body = "{}"
    }

    nonisolated(unsafe) static var replies: [String: Reply] = [:]
    nonisolated(unsafe) static var requests: [URLRequest] = []
    private static let lock = NSLock()

    /// "GET /api/me" -> reply.
    static func reply(_ key: String, status: Int = 200, _ body: String) { lock.withLock { replies[key] = Reply(status: status, body: body) } }

    static func reset() { lock.withLock { replies = [:]; requests = [] } }

    static var seen: [URLRequest] { lock.withLock { requests } }

    static var configuration: URLSessionConfiguration {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [StubServer.self]
        return c
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var r = request
        if r.httpBody == nil, let stream = r.httpBodyStream {
            stream.open()
            var data = Data()
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                data.append(buf, count: n)
            }
            stream.close()
            r.httpBody = data
        }
        let key = "\(r.httpMethod ?? "GET") \(r.url?.path ?? "")"
        let reply = Self.lock.withLock { () -> Reply? in
            Self.requests.append(r)
            return Self.replies[key]
        } ?? Reply(status: 404, body: #"{"error":{"code":"not_found","message":"no stub for \#(key)"}}"#)
        let response = HTTPURLResponse(url: r.url!, statusCode: reply.status, httpVersion: "HTTP/1.1",
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(reply.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
