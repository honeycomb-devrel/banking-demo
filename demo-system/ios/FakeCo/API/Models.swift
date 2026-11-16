// Types of the public API, section 3 of demo-system/SPEC.md, as in the Android app (api/Models.kt).
// JSON keys are snake_case; ApiJSON converts them to these camelCase names. Unknown fields are ignored and
// fields the server may leave out get the same defaults as on Android.
import Foundation

enum Role: String, Codable, CaseIterable, Sendable {
    case customer, support, operations, compliance
}

// MARK: 3.1 Session

struct Person: Codable, Hashable, Identifiable, Sendable {
    var id: String
    var role: Role
    var name: String
    var email: String = ""
    var note: String = ""
    var accountId: String?

    init(id: String, role: Role, name: String, email: String = "", note: String = "", accountId: String? = nil) {
        self.id = id
        self.role = role
        self.name = name
        self.email = email
        self.note = note
        self.accountId = accountId
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        role = try c.decode(Role.self, forKey: .role)
        name = try c.decode(String.self, forKey: .name)
        email = try c.decodeIfPresent(String.self, forKey: .email) ?? ""
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
        accountId = try c.decodeIfPresent(String.self, forKey: .accountId)
    }
}

struct Personas: Codable, Sendable {
    var customers: [Person]
    var staff: [Person]
}

struct LoginResponse: Codable, Sendable {
    var token: String
    var user: Person
}

struct AppConfig: Codable, Sendable {
    var serviceName: String = ""
    var version: String = ""
    var otlpPath: String = ""
    var environment: String = ""
    /// Nil, or a URL template with {trace_id}: show a "View trace" link next to assistant messages.
    var honeycombTraceUrl: String?

    init(serviceName: String = "", version: String = "", otlpPath: String = "", environment: String = "", honeycombTraceUrl: String? = nil) {
        self.serviceName = serviceName
        self.version = version
        self.otlpPath = otlpPath
        self.environment = environment
        self.honeycombTraceUrl = honeycombTraceUrl
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        serviceName = try c.decodeIfPresent(String.self, forKey: .serviceName) ?? ""
        version = try c.decodeIfPresent(String.self, forKey: .version) ?? ""
        otlpPath = try c.decodeIfPresent(String.self, forKey: .otlpPath) ?? ""
        environment = try c.decodeIfPresent(String.self, forKey: .environment) ?? ""
        honeycombTraceUrl = try c.decodeIfPresent(String.self, forKey: .honeycombTraceUrl)
    }
}

// MARK: 3.2 Customer

struct Account: Codable, Hashable, Sendable {
    var id: String
    var cashBalance: Double
    var walletBalance: Double
    var investedValue: Double
    var totalValue: Double
}

struct AllocationItem: Codable, Hashable, Sendable {
    var assetClass: String
    var percent: Double
    var value: Double
}

struct Summary: Codable, Sendable {
    var customer: Person
    var account: Account
    var allocation: [AllocationItem]
}

struct Trade: Codable, Hashable, Identifiable, Sendable {
    var id: String
    var side: String
    var symbol: String
    var quantity: Double
    var orderType: String = "market"
    var status: String
    var filledQuantity: Double = 0
    var avgPrice: Double?
    var ticketId: String?
    var rejectReason: String?
    var createdAt: String = ""
    var updatedAt: String = ""

    init(id: String, side: String, symbol: String, quantity: Double, orderType: String = "market", status: String,
         filledQuantity: Double = 0, avgPrice: Double? = nil, ticketId: String? = nil, rejectReason: String? = nil,
         createdAt: String = "", updatedAt: String = "") {
        self.id = id
        self.side = side
        self.symbol = symbol
        self.quantity = quantity
        self.orderType = orderType
        self.status = status
        self.filledQuantity = filledQuantity
        self.avgPrice = avgPrice
        self.ticketId = ticketId
        self.rejectReason = rejectReason
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        side = try c.decode(String.self, forKey: .side)
        symbol = try c.decode(String.self, forKey: .symbol)
        quantity = try c.decode(Double.self, forKey: .quantity)
        orderType = try c.decodeIfPresent(String.self, forKey: .orderType) ?? "market"
        status = try c.decode(String.self, forKey: .status)
        filledQuantity = try c.decodeIfPresent(Double.self, forKey: .filledQuantity) ?? 0
        avgPrice = try c.decodeIfPresent(Double.self, forKey: .avgPrice)
        ticketId = try c.decodeIfPresent(String.self, forKey: .ticketId)
        rejectReason = try c.decodeIfPresent(String.self, forKey: .rejectReason)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
    }
}

struct Transfer: Codable, Hashable, Identifiable, Sendable {
    var id: String
    var direction: String
    var amount: Double
    var counterparty: String
    var status: String
    var ticketId: String?
    var reason: String?
    var createdAt: String = ""
    var updatedAt: String = ""

    init(id: String, direction: String, amount: Double, counterparty: String, status: String, ticketId: String? = nil,
         reason: String? = nil, createdAt: String = "", updatedAt: String = "") {
        self.id = id
        self.direction = direction
        self.amount = amount
        self.counterparty = counterparty
        self.status = status
        self.ticketId = ticketId
        self.reason = reason
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        direction = try c.decode(String.self, forKey: .direction)
        amount = try c.decode(Double.self, forKey: .amount)
        counterparty = try c.decode(String.self, forKey: .counterparty)
        status = try c.decode(String.self, forKey: .status)
        ticketId = try c.decodeIfPresent(String.self, forKey: .ticketId)
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
    }
}

struct AppNotification: Codable, Hashable, Identifiable, Sendable {
    var id: Int64
    var kind: String
    var text: String
    var createdAt: String
}

// MARK: 3.3 Chat

struct ConversationSummary: Codable, Hashable, Identifiable, Sendable {
    var id: String
    var title: String
    var updatedAt: String
    var messageCount: Int
}

struct Conversation: Codable, Sendable {
    var id: String
    var customerId: String
    var messages: [Message]
}

struct Message: Codable, Hashable, Identifiable, Sendable {
    var id: Int64
    /// "user", "assistant" or "support".
    var role: String
    var text: String = ""
    var cards: [Card] = []
    /// "ok", "tool_timeout_recovered", "context_overflow", "agent_bug", "error" or nil.
    var outcome: String?
    var traceId: String?
    /// "up", "down" or nil.
    var feedback: String?
    var author: String?
    var createdAt: String = ""

    init(id: Int64, role: String, text: String = "", cards: [Card] = [], outcome: String? = nil, traceId: String? = nil,
         feedback: String? = nil, author: String? = nil, createdAt: String = "") {
        self.id = id
        self.role = role
        self.text = text
        self.cards = cards
        self.outcome = outcome
        self.traceId = traceId
        self.feedback = feedback
        self.author = author
        self.createdAt = createdAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int64.self, forKey: .id)
        role = try c.decode(String.self, forKey: .role)
        text = try c.decodeIfPresent(String.self, forKey: .text) ?? ""
        cards = try c.decodeIfPresent([Card].self, forKey: .cards) ?? []
        outcome = try c.decodeIfPresent(String.self, forKey: .outcome)
        traceId = try c.decodeIfPresent(String.self, forKey: .traceId)
        feedback = try c.decodeIfPresent(String.self, forKey: .feedback)
        author = try c.decodeIfPresent(String.self, forKey: .author)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }
}

struct ChatRequest: Codable, Sendable {
    var conversationId: String?
    var message: String
    /// True when the text came from a button (chip, card), false when typed.
    var chip: Bool

    // Encodes conversation_id as null for a new conversation, as the web and Android apps do.
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(conversationId, forKey: .conversationId)
        try c.encode(message, forKey: .message)
        try c.encode(chip, forKey: .chip)
    }
}

struct ChatResponse: Codable, Sendable {
    var conversationId: String
    var message: Message
}

struct FeedbackRequest: Codable, Sendable {
    var rating: String
}

struct OkResponse: Codable, Sendable {
    var ok: Bool = true

    init(ok: Bool = true) { self.ok = ok }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = try c.decodeIfPresent(Bool.self, forKey: .ok) ?? true
    }
}

/// Chat cards (SPEC 3.3). Unknown card types decode as `.unknown` and are not drawn.
enum Card: Codable, Hashable, Sendable {
    struct TradeItem: Codable, Hashable, Sendable {
        var id: String
        var side: String
        var symbol: String
        var quantity: Double
        var status: String
    }

    struct Move: Codable, Hashable, Sendable {
        var assetClass: String
        var from: Double
        var to: Double
    }

    case allocation(items: [AllocationItem])
    case trades(items: [TradeItem])
    case transferForm
    case confirm(kind: String, title: String, lines: [String])
    case rebalancePlan(moves: [Move])
    case ticket(ticketId: String, kind: String, state: String)
    case chips(options: [String])
    case valuations(count: Int, total: Double)
    case unknown(type: String)

    private enum CodingKeys: String, CodingKey {
        case type, items, kind, title, lines, moves, ticketId, state, options, count, total
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = try c.decodeIfPresent(String.self, forKey: .type) ?? ""
        switch type {
        case "allocation": self = .allocation(items: try c.decode([AllocationItem].self, forKey: .items))
        case "trades": self = .trades(items: try c.decode([TradeItem].self, forKey: .items))
        case "transfer_form": self = .transferForm
        case "confirm":
            self = .confirm(kind: try c.decode(String.self, forKey: .kind), title: try c.decode(String.self, forKey: .title),
                            lines: try c.decodeIfPresent([String].self, forKey: .lines) ?? [])
        case "rebalance_plan": self = .rebalancePlan(moves: try c.decode([Move].self, forKey: .moves))
        case "ticket":
            self = .ticket(ticketId: try c.decode(String.self, forKey: .ticketId), kind: try c.decode(String.self, forKey: .kind),
                           state: try c.decode(String.self, forKey: .state))
        case "chips": self = .chips(options: try c.decode([String].self, forKey: .options))
        case "valuations": self = .valuations(count: try c.decode(Int.self, forKey: .count), total: try c.decode(Double.self, forKey: .total))
        default: self = .unknown(type: type)
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        switch self {
        case let .allocation(items): try c.encode("allocation", forKey: .type); try c.encode(items, forKey: .items)
        case let .trades(items): try c.encode("trades", forKey: .type); try c.encode(items, forKey: .items)
        case .transferForm: try c.encode("transfer_form", forKey: .type)
        case let .confirm(kind, title, lines):
            try c.encode("confirm", forKey: .type); try c.encode(kind, forKey: .kind); try c.encode(title, forKey: .title)
            try c.encode(lines, forKey: .lines)
        case let .rebalancePlan(moves): try c.encode("rebalance_plan", forKey: .type); try c.encode(moves, forKey: .moves)
        case let .ticket(ticketId, kind, state):
            try c.encode("ticket", forKey: .type); try c.encode(ticketId, forKey: .ticketId); try c.encode(kind, forKey: .kind)
            try c.encode(state, forKey: .state)
        case let .chips(options): try c.encode("chips", forKey: .type); try c.encode(options, forKey: .options)
        case let .valuations(count, total):
            try c.encode("valuations", forKey: .type); try c.encode(count, forKey: .count); try c.encode(total, forKey: .total)
        case let .unknown(type): try c.encode(type, forKey: .type)
        }
    }
}

// MARK: 3.4 Support

struct ConversationRow: Codable, Hashable, Identifiable, Sendable {
    var id: String
    var customerId: String
    var customerName: String
    var title: String
    var lastOutcome: String?
    var hasNegativeFeedback: Bool = false
    var messageCount: Int = 0
    var updatedAt: String = ""

    init(id: String, customerId: String, customerName: String, title: String, lastOutcome: String? = nil,
         hasNegativeFeedback: Bool = false, messageCount: Int = 0, updatedAt: String = "") {
        self.id = id
        self.customerId = customerId
        self.customerName = customerName
        self.title = title
        self.lastOutcome = lastOutcome
        self.hasNegativeFeedback = hasNegativeFeedback
        self.messageCount = messageCount
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        customerId = try c.decode(String.self, forKey: .customerId)
        customerName = try c.decode(String.self, forKey: .customerName)
        title = try c.decode(String.self, forKey: .title)
        lastOutcome = try c.decodeIfPresent(String.self, forKey: .lastOutcome)
        hasNegativeFeedback = try c.decodeIfPresent(Bool.self, forKey: .hasNegativeFeedback) ?? false
        messageCount = try c.decodeIfPresent(Int.self, forKey: .messageCount) ?? 0
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
    }
}

// MARK: 3.5 Operations

struct Service: Codable, Hashable, Identifiable, Sendable {
    var name: String
    var kind: String
    var healthy: Bool
    var latencyMs: Double
    var id: String { name }
}

struct Queue: Codable, Hashable, Identifiable, Sendable {
    var queue: String
    var ready: Int
    var inflight: Int
    var retry: Int
    var dlq: Int
    var oldestReadyAgeS: Double = 0
    var consumer: String = ""
    var processed5m: Int = 0
    var failed5m: Int = 0
    var id: String { queue }

    // ApiJSON's convertFromSnakeCase turns "processed_5m" into "processed5M".
    private enum CodingKeys: String, CodingKey {
        case queue, ready, inflight, retry, dlq, oldestReadyAgeS, consumer
        case processed5m = "processed5M", failed5m = "failed5M"
    }

    init(queue: String, ready: Int, inflight: Int, retry: Int, dlq: Int, oldestReadyAgeS: Double = 0, consumer: String = "",
         processed5m: Int = 0, failed5m: Int = 0) {
        self.queue = queue
        self.ready = ready
        self.inflight = inflight
        self.retry = retry
        self.dlq = dlq
        self.oldestReadyAgeS = oldestReadyAgeS
        self.consumer = consumer
        self.processed5m = processed5m
        self.failed5m = failed5m
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        queue = try c.decode(String.self, forKey: .queue)
        ready = try c.decode(Int.self, forKey: .ready)
        inflight = try c.decode(Int.self, forKey: .inflight)
        retry = try c.decode(Int.self, forKey: .retry)
        dlq = try c.decode(Int.self, forKey: .dlq)
        oldestReadyAgeS = try c.decodeIfPresent(Double.self, forKey: .oldestReadyAgeS) ?? 0
        consumer = try c.decodeIfPresent(String.self, forKey: .consumer) ?? ""
        processed5m = try c.decodeIfPresent(Int.self, forKey: .processed5m) ?? 0
        failed5m = try c.decodeIfPresent(Int.self, forKey: .failed5m) ?? 0
    }
}

// MARK: 3.6 Compliance

struct Hold: Codable, Hashable, Identifiable, Sendable {
    var transfer: Transfer
    var customer: Person
    var ticketId: String
    var riskScore: Double
    var holdReason: String
    var id: String { transfer.id }
}

struct ErrorBody: Codable, Sendable {
    var error: ErrorDetail?
}

struct ErrorDetail: Codable, Sendable {
    var code: String = "error"
    var message: String = ""

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        code = try c.decodeIfPresent(String.self, forKey: .code) ?? "error"
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
    }
}
