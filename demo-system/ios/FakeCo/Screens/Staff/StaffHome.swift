// The staff home lists, drawn from the web pages support/Conversations.tsx, ops/Overview.tsx and compliance/Holds.tsx
// as in the Android app (ui/staff/StaffHome.kt). They only draw what they are given: StaffHomeScreen.swift loads the
// data, so tests render them with sample data.
import SwiftUI
import UIKit

private func webTools(_ role: Role) -> String {
    switch role {
    case .support: "Transcripts, tool calls and replies to customers are in the web app."
    case .operations: "Queue messages, dead-letter replay, faults and runs are in the web app."
    case .compliance: "To approve or reject a hold, use the web app."
    case .customer: "The full staff tools are in the web app."
    }
}

/// The frame of every staff home: the role's `content` in a scroll view, and where the full tools are.
struct StaffHome<Content: View>: View {
    let person: Person
    @ViewBuilder let content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                content
                Muted("This is a read-only view. \(webTools(person.role))")
                    .padding(.top, 4)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
        }
        .background(Theme.background)
        .accessibilityIdentifier("staff.home")
    }
}

// MARK: Support

struct SupportHome: View {
    let conversations: Load<[ConversationRow]>
    @Binding var filter: SupportFilter

    var body: some View {
        Panel(title: "Recent conversations", padded: false) {
            filters
            LoadSection(load: conversations, title: "Conversations") { rows in
                if rows.isEmpty {
                    Muted(filter == SupportFilter() ? "No conversations yet." : "No conversations match.")
                        .padding(16)
                }
                ForEach(Array(rows.enumerated()), id: \.element.id) { i, c in
                    if i > 0 { Divider().overlay(Theme.outline) }
                    row(c)
                }
            }
        }
    }

    private var filters: some View {
        HStack(spacing: 8) {
            Menu {
                Picker("Outcome", selection: $filter.outcome) {
                    Text("Any outcome").tag("")
                    ForEach(SupportFilter.outcomes, id: \.self) { Text(StaffFormat.label($0)).tag($0) }
                }
            } label: {
                FilterChip(text: filter.outcome.isEmpty ? "Any outcome" : StaffFormat.label(filter.outcome), on: !filter.outcome.isEmpty, chevron: true)
            }
            .accessibilityIdentifier("staff.filter.outcome")
            Button { filter.downOnly.toggle() } label: {
                FilterChip(text: "👎 Thumbs-down only", on: filter.downOnly, chevron: false)
            }
            .buttonStyle(.plain)
            .accessibilityAddTraits(filter.downOnly ? .isSelected : [])
            .accessibilityIdentifier("staff.filter.thumbsDown")
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .padding(.bottom, 8)
    }

    private func row(_ c: ConversationRow) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 6) {
                Text(c.customerName).fontWeight(.semibold).lineLimit(1)
                Muted(c.customerId, mono: true)
                Spacer(minLength: 6)
                Muted(whenText(c.updatedAt))
            }
            Text(c.title).lineLimit(2)
            HStack(spacing: 6) {
                if let outcome = c.lastOutcome { StaffBadge(text: StaffFormat.label(outcome), tone: StaffFormat.outcomeTone(outcome)) } else { Muted("–") }
                if c.hasNegativeFeedback { StaffBadge(text: "👎", tone: .bad) }
                Muted("\(c.messageCount) message\(c.messageCount == 1 ? "" : "s")").lineLimit(1)
            }
            .padding(.top, 4)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }
}

private struct FilterChip: View {
    let text: String
    let on: Bool
    let chevron: Bool

    var body: some View {
        HStack(spacing: 4) {
            Text(text)
            if chevron { Image(systemName: "chevron.down").font(.caption2.weight(.bold)) }
        }
        .font(.footnote.weight(.semibold))
        .foregroundStyle(on ? Theme.primary : Theme.onSurfaceVariant)
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(on ? Theme.primaryContainer : Palette.neutralSoft, in: Capsule())
        .overlay(Capsule().stroke(on ? Theme.primary : Theme.outline))
    }
}

// MARK: Operations

struct OperationsHome: View {
    let services: Load<[Service]>
    let queues: Load<[Queue]>

    var body: some View {
        Muted("Refreshes every 5 s")
        LoadSection(load: services, title: "Services") { rows in
            let healthy = rows.filter(\.healthy).count
            Panel(title: "Services", action: StaffBadge(text: "\(healthy)/\(rows.count) healthy", tone: healthy == rows.count ? .ok : .bad), padded: false) {
                ForEach(Array(StaffFormat.servicesInOrder(rows).enumerated()), id: \.element.id) { i, s in
                    if i > 0 { Divider().overlay(Theme.outline) }
                    service(s)
                }
            }
        }
        LoadSection(load: queues, title: "Queues") { rows in
            Panel(title: "Queues", padded: false) {
                ForEach(Array(rows.enumerated()), id: \.element.id) { i, q in
                    if i > 0 { Divider().overlay(Theme.outline) }
                    queue(q)
                }
            }
        }
    }

    private func service(_ s: Service) -> some View {
        HStack(spacing: 10) {
            Circle().fill(s.healthy ? Palette.ok : Palette.bad).frame(width: 10, height: 10)
            VStack(alignment: .leading, spacing: 0) {
                Text(s.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                Muted(s.kind)
            }
            Spacer(minLength: 6)
            if s.healthy {
                Muted("\(num(s.latencyMs)) ms")
            } else {
                Text("down").font(.caption.weight(.semibold)).foregroundStyle(Palette.bad)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .background(s.healthy ? Color.clear : Palette.badSoft)
    }

    private func queue(_ q: Queue) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(q.queue).fontWeight(.semibold)
                if !q.consumer.isEmpty { Muted("→ \(q.consumer)") }
            }
            HStack(spacing: 6) {
                Count(label: "Ready", value: q.ready, hot: false)
                Count(label: "In flight", value: q.inflight, hot: false)
                Count(label: "Retry", value: q.retry, hot: false)
                Count(label: "Dead", value: q.dlq, hot: q.dlq > 0)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }
}

private struct Count: View {
    let label: String
    let value: Int
    let hot: Bool

    var body: some View {
        VStack(spacing: 0) {
            Text(num(Double(value))).fontWeight(.bold).foregroundStyle(hot ? Palette.bad : Theme.onSurface)
            Text(label).font(.caption2.weight(.medium)).foregroundStyle(hot ? Palette.bad : Theme.onSurfaceVariant)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 6)
        .background(hot ? Palette.badSoft : Palette.neutralSoft, in: RoundedRectangle(cornerRadius: 8))
    }
}

// MARK: Compliance

struct ComplianceHome: View {
    let holds: Load<[Hold]>

    var body: some View {
        LoadSection(load: holds, title: "Held transfers") { rows in
            if rows.isEmpty {
                Panel(title: "Held transfers") { Muted("No transfers are waiting for a decision.") }
            } else {
                Text("Held transfers (\(rows.count))").font(.headline)
                ForEach(rows) { hold($0) }
            }
        }
    }

    private func hold(_ h: Hold) -> some View {
        let risk = StaffFormat.riskPercent(h.riskScore)
        return Panel {
            HStack {
                Text("\(usd(h.transfer.amount)) \(h.transfer.direction == "in" ? "deposit" : "withdrawal")").font(.headline)
                Spacer(minLength: 6)
                StaffBadge(text: "Risk \(risk)%", tone: StaffFormat.riskTone(risk))
            }
            HStack(spacing: 6) {
                Text(h.customer.name).fontWeight(.semibold)
                Muted(h.customer.id, mono: true)
            }
            .padding(.top, -4)
            Muted("\(h.transfer.id) · \(h.transfer.counterparty == "bank" ? "Bank" : "Card account") · ticket \(h.ticketId) · \(whenText(h.transfer.createdAt))")
            Text("Held: \(h.holdReason)")
                .font(.subheadline)
                .foregroundStyle(Palette.warn)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Palette.warnSoft, in: RoundedRectangle(cornerRadius: 8))
                .padding(.top, 2)
        }
    }
}

/// Labels, colors and order of the staff lists, as on the web and Android.
enum StaffFormat {
    enum Tone { case ok, warn, bad, info, neutral }

    /// "tool_timeout_recovered" -> "Tool timeout recovered", like format.ts label().
    static func label(_ s: String) -> String {
        let t = s.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: ".", with: " ")
        return t.prefix(1).uppercased() + t.dropFirst()
    }

    static func outcomeTone(_ outcome: String) -> Tone {
        switch outcome {
        case "ok": .ok
        case "tool_timeout_recovered": .warn
        case "error", "context_overflow", "agent_bug": .bad
        default: .neutral
        }
    }

    /// Down services first, then by name.
    static func servicesInOrder(_ rows: [Service]) -> [Service] {
        rows.sorted { ($0.healthy ? 1 : 0, $0.name) < ($1.healthy ? 1 : 0, $1.name) }
    }

    static func riskPercent(_ score: Double) -> Int { Int((score * 100).rounded()) }

    static func riskTone(_ percent: Int) -> Tone { percent >= 75 ? .bad : percent >= 40 ? .warn : .info }
}

// MARK: Shared pieces

/// A spinner on the first load, the error when there is no data, else `content` (error above it after a failed
/// reload).
private struct LoadSection<T, Content: View>: View {
    let load: Load<T>
    let title: String
    @ViewBuilder let content: (T) -> Content

    var body: some View {
        ErrorBox(message: load.error.map { "\(title): \($0)" })
        if let data = load.data {
            content(data)
        } else if load.loading {
            LoadingView()
        }
    }
}

/// A card with an optional title row; unpadded panels hold rows that have their own padding.
private struct Panel<Action: View, Content: View>: View {
    var title: String?
    var action: Action
    var padded: Bool
    @ViewBuilder var content: Content

    init(title: String? = nil, action: Action, padded: Bool = true, @ViewBuilder content: () -> Content) {
        self.title = title
        self.action = action
        self.padded = padded
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: padded ? 8 : 0) {
            if let title {
                HStack {
                    Text(title).font(.headline)
                    Spacer(minLength: 6)
                    action
                }
                .padding(.horizontal, padded ? 0 : 16)
                .padding(.bottom, padded ? 4 : 8)
            }
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, padded ? 16 : 0)
        .padding(.top, padded || title != nil ? 16 : 0)
        .padding(.bottom, padded ? 16 : 4)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.outline))
    }
}

private extension Panel where Action == EmptyView {
    init(title: String? = nil, padded: Bool = true, @ViewBuilder content: () -> Content) {
        self.init(title: title, action: EmptyView(), padded: padded, content: content)
    }
}

private struct Muted: View {
    let text: String
    var mono = false

    init(_ text: String, mono: Bool = false) {
        self.text = text
        self.mono = mono
    }

    var body: some View {
        Text(text)
            .font(mono ? .caption.monospaced() : .caption)
            .foregroundStyle(Theme.onSurfaceVariant)
    }
}

/// A pill like the web's StaffBadge (badge-ok, badge-warn, ...).
private struct StaffBadge: View {
    let text: String
    let tone: StaffFormat.Tone

    var body: some View {
        let (fg, bg): (Color, Color) = switch tone {
        case .ok: (Palette.ok, Palette.okSoft)
        case .warn: (Palette.warn, Palette.warnSoft)
        case .bad: (Palette.bad, Palette.badSoft)
        case .info: (Palette.info, Palette.infoSoft)
        case .neutral: (Theme.onSurfaceVariant, Palette.neutralSoft)
        }
        Text(text)
            .font(.caption.weight(.bold))
            .foregroundStyle(fg)
            .lineLimit(1)
            .padding(.horizontal, 9)
            .padding(.vertical, 2)
            .background(bg, in: Capsule())
    }
}

/// Status colors of the web app (--ok, --warn, --bad, --info and their -soft, --surface-2 in app.css), light and dark.
private enum Palette {
    static let ok = color(0x0F7A3D, 0x5FD68D)
    static let okSoft = color(0xDCF5E6, 0x123222)
    static let warn = color(0x8A5A00, 0xF1C35A)
    static let warnSoft = color(0xFDF0CF, 0x3A2D0C)
    static let bad = color(0xB3261E, 0xFF8B82)
    static let badSoft = color(0xFDE4E1, 0x421A18)
    static let info = color(0x14597A, 0x7CC8EC)
    static let infoSoft = color(0xDFF1FA, 0x11303F)
    static let neutralSoft = color(0xEEF1F7, 0x202938)

    private static func color(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? rgb(dark) : rgb(light) })
    }

    private static func rgb(_ v: UInt32) -> UIColor {
        UIColor(red: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255, blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }
}
