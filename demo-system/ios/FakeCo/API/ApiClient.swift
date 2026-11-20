// Typed client for the public API (demo-system/SPEC.md section 3), as in the Android app (api/ApiClient.kt). Every
// call is a URLSession data task, which the OpenTelemetry URLSession instrumentation wraps (Telemetry.swift): each call
// is a CLIENT span named after its method, and the request carries W3C traceparent, so the backend trace continues
// the app's.
import Foundation
import OpenTelemetryApi

/// A failed call. `status` 0 means the server could not be reached.
struct ApiError: Error, LocalizedError, Equatable {
    var status: Int
    var code: String
    var message: String
    var errorDescription: String? { message }
}

/// JSON coding of the API: snake_case on the wire, camelCase in Swift.
enum ApiJSON {
    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        return e
    }()
}

/// Rides along with a chat request (a URLProtocol property). The telemetry callbacks put app.chat.chip on its client
/// span and write the span into `spanContext`, so feedback on the answer can point at the span that fetched it.
final class ChatCallTag: @unchecked Sendable {
    static let propertyKey = "com.fakeco.securities.chat-call"
    private static let lock = NSLock()
    private static var open: [String: ChatCallTag] = [:]

    let id = UUID().uuidString
    let chip: Bool
    private let lock = NSLock()
    private var _spanContext: SpanContext?
    private var _start: Date?
    private var _end: Date?

    init(chip: Bool) { self.chip = chip }

    var spanContext: SpanContext? { lock.withLock { _spanContext } }
    /// When the client span started; nil when telemetry did not see the call.
    var start: Date? { lock.withLock { _start } }
    /// When the client span ended; nil when telemetry did not see the call.
    var end: Date? { lock.withLock { _end } }

    func spanStarted(_ context: SpanContext, at date: Date) { lock.withLock { _spanContext = context; _start = date } }
    func spanEnded(at date: Date) { lock.withLock { _end = date } }

    /// Makes the tag findable from the request it is attached to, until `close`.
    static func register(_ tag: ChatCallTag, on request: inout URLRequest) {
        lock.withLock { open[tag.id] = tag }
        let mutable = (request as NSURLRequest).mutableCopy() as! NSMutableURLRequest
        URLProtocol.setProperty(tag.id, forKey: propertyKey, in: mutable)
        request = mutable as URLRequest
    }

    static func find(_ request: URLRequest) -> ChatCallTag? {
        guard let id = URLProtocol.property(forKey: propertyKey, in: request) as? String else { return nil }
        return lock.withLock { open[id] }
    }

    static func close(_ tag: ChatCallTag) { _ = lock.withLock { open.removeValue(forKey: tag.id) } }
}

/// A chat answer with the client span that fetched it (nil when telemetry is off).
struct ChatResult: Sendable {
    var response: ChatResponse
    var clientSpan: SpanContext?
    var clientSpanEnd: Date?
}

final class ApiClient: @unchecked Sendable {
    private let settings: AppSettings
    private let session: SessionStore
    private let appVersion: String
    private let urlSession: URLSession
    private let chatURLSession: URLSession

    /// Called on the main actor when a call with a token comes back 401 (sign in again).
    @MainActor var onUnauthorized: () -> Void = {}

    /// `configuration` is for tests (a stub URLProtocol); the app uses the default.
    init(settings: AppSettings, session: SessionStore, appVersion: String, configuration: URLSessionConfiguration = .default) {
        self.settings = settings
        self.session = session
        self.appVersion = appVersion
        let normal = configuration.copy() as! URLSessionConfiguration
        normal.timeoutIntervalForRequest = 30
        urlSession = URLSession(configuration: normal)
        // POST /api/chat can take minutes (a runaway valuation); concierge-api gives up after 300 s and nginx after 330 s.
        let chat = configuration.copy() as! URLSessionConfiguration
        chat.timeoutIntervalForRequest = 335
        chat.timeoutIntervalForResource = 335
        chatURLSession = URLSession(configuration: chat)
    }

    // MARK: 3.1 Session
    func config() async throws -> AppConfig { try await get("/config") }
    func personas() async throws -> Personas { try await get("/personas") }
    func login(userId: String) async throws -> LoginResponse { try await post("/login", ["user_id": userId]) }
    func me() async throws -> Person { try await get("/me") }

    // MARK: 3.2 Customer
    func summary() async throws -> Summary { try await get("/summary") }
    func trades(status: String = "all") async throws -> [Trade] { try await get("/trades\(qs(("status", status)))") }
    func transfers() async throws -> [Transfer] { try await get("/transfers") }
    func notifications() async throws -> [AppNotification] { try await get("/notifications") }

    // MARK: 3.3 Chat
    func conversations() async throws -> [ConversationSummary] { try await get("/conversations") }
    func conversation(id: String) async throws -> Conversation { try await get("/conversations/\(enc(id))") }

    func chat(conversationId: String?, message: String, chip: Bool) async throws -> ChatResult {
        let tag = ChatCallTag(chip: chip)
        defer { ChatCallTag.close(tag) }
        let body = try ApiJSON.encoder.encode(ChatRequest(conversationId: conversationId, message: message, chip: chip))
        let res: ChatResponse = try decode(try await send("POST", "/chat", body: body, urlSession: chatURLSession, tag: tag))
        return ChatResult(response: res, clientSpan: tag.spanContext, clientSpanEnd: tag.end)
    }

    @discardableResult
    func feedback(messageId: Int64, rating: String) async throws -> OkResponse {
        try await post("/messages/\(messageId)/feedback", FeedbackRequest(rating: rating))
    }

    // MARK: 3.4 Support
    func supportConversations(outcome: String? = nil, feedback: String? = nil, limit: Int = 50) async throws -> [ConversationRow] {
        try await get("/support/conversations\(qs(("outcome", outcome), ("feedback", feedback), ("limit", String(limit))))")
    }

    // MARK: 3.5 Operations
    func opsServices() async throws -> [Service] { try await get("/ops/services") }
    func opsQueues() async throws -> [Queue] { try await get("/ops/queues") }

    // MARK: 3.6 Compliance
    func holds() async throws -> [Hold] { try await get("/compliance/holds") }

    // MARK: Plumbing

    private func get<R: Decodable>(_ path: String) async throws -> R {
        try decode(try await send("GET", path, body: nil, urlSession: urlSession, tag: nil))
    }

    private func post<B: Encodable, R: Decodable>(_ path: String, _ body: B) async throws -> R {
        try decode(try await send("POST", path, body: try ApiJSON.encoder.encode(body), urlSession: urlSession, tag: nil))
    }

    private func decode<R: Decodable>(_ data: Data) throws -> R {
        do {
            return try ApiJSON.decoder.decode(R.self, from: data)
        } catch {
            throw ApiError(status: 200, code: "bad_response", message: "The server sent an answer the app does not understand.")
        }
    }

    /// Sends one request and returns the response body, or throws `ApiError`.
    private func send(_ method: String, _ path: String, body: Data?, urlSession: URLSession, tag: ChatCallTag?) async throws -> Data {
        let server = settings.serverURL
        guard let url = URL(string: "\(server)/api\(path)"), let scheme = url.scheme, ["http", "https"].contains(scheme), url.host != nil else {
            throw ApiError(status: 0, code: "bad_url", message: "The server address is not a valid URL: \(server)")
        }
        let token = session.token
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if body != nil { request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        // The backend's app_hang_on_send fault looks at this (SPEC 3.5).
        request.setValue(appVersion, forHTTPHeaderField: "x-app-version")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let tag { ChatCallTag.register(tag, on: &request) }

        // A completion-handler data task: the form the URLSession instrumentation instruments most reliably.
        let (data, response): (Data, URLResponse) = try await withCheckedThrowingContinuation { cont in
            urlSession.dataTask(with: request) { data, response, error in
                if let error {
                    cont.resume(throwing: ApiError(status: 0, code: "network", message: "Could not reach the server. (\(error.localizedDescription))"))
                } else if let response {
                    cont.resume(returning: (data ?? Data(), response))
                } else {
                    cont.resume(throwing: ApiError(status: 0, code: "network", message: "Could not reach the server."))
                }
            }.resume()
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let detail = (try? ApiJSON.decoder.decode(ErrorBody.self, from: data))?.error
            if status == 401, token != nil { await MainActor.run { onUnauthorized() } }
            let message = detail?.message.nonEmpty ?? "\(status) \(HTTPURLResponse.localizedString(forStatusCode: status))"
            throw ApiError(status: status, code: detail?.code ?? "error", message: message)
        }
        return data
    }

    private func enc(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: "/?&=+#"))) ?? s
    }

    private func qs(_ params: (String, String?)...) -> String {
        let parts = params.compactMap { k, v -> String? in
            guard let v, !v.isEmpty, v != "all" else { return nil }
            return "\(k)=\(v.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed.subtracting(CharacterSet(charactersIn: "&=+#"))) ?? v)"
        }
        return parts.isEmpty ? "" : "?" + parts.joined(separator: "&")
    }
}
