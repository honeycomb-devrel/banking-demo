// The chat cards of SPEC 3.3, as the web's components/Cards.tsx and the Android ui/chat/Cards.kt draw them. Unknown
// cards draw nothing.
import SwiftUI

/// What a card's buttons do (CardActions in Cards.tsx).
struct CardActions {
    /// Send a message as if the user pressed a button (chip: true).
    var send: (String) -> Void
    /// Put text in the message box without sending.
    var fill: (String) -> Void
    /// Buttons are off while a reply is pending.
    var disabled: Bool
    /// Only the newest confirm card has live buttons.
    var confirmLive: Bool
}

struct CardView: View {
    let card: Card
    let actions: CardActions

    var body: some View {
        let off = actions.disabled
        switch card {
        case let .allocation(items):
            ChatCard {
                CardTitle("Allocation")
                Donut(items: items, size: 110)
            }
        case let .trades(items):
            ChatCard {
                CardTitle("Trades")
                if items.isEmpty { Text("No trades.").foregroundStyle(Theme.onSurfaceVariant) }
                ForEach(Array(items.enumerated()), id: \.offset) { i, t in
                    if i > 0 { Divider().overlay(Theme.outline) }
                    Button { actions.fill("Change trade \(t.id) to") } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("\(t.side.capitalizedFirst) \(num(t.quantity)) \(t.symbol)").fontWeight(.semibold)
                                Text(t.id).font(.caption.monospaced()).foregroundStyle(Theme.onSurfaceVariant)
                            }
                            Spacer(minLength: 8)
                            Badge(value: t.status)
                        }
                        .padding(.horizontal, 4)
                        .padding(.vertical, 6)
                        .frame(minHeight: 48)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(off)
                    .accessibilityHint("Change this trade")
                }
                if !items.isEmpty {
                    Text("Tap a trade to change it.").font(.caption).foregroundStyle(Theme.onSurfaceVariant).padding(.top, 6)
                }
            }
        case .transferForm:
            TransferForm(actions: actions)
        case let .confirm(kind, title, lines):
            ConfirmCard(kind: kind, title: title, lines: lines, actions: actions)
        case let .rebalancePlan(moves):
            ChatCard {
                CardTitle("Rebalance plan")
                Grid(alignment: .leading, horizontalSpacing: 8, verticalSpacing: 6) {
                    GridRow {
                        Text("Asset class").gridColumnAlignment(.leading)
                        Text("From").gridColumnAlignment(.trailing)
                        Text("To").gridColumnAlignment(.trailing)
                    }
                    .font(.caption.weight(.medium))
                    .foregroundStyle(Theme.onSurfaceVariant)
                    ForEach(Array(moves.enumerated()), id: \.offset) { _, m in
                        Divider().overlay(Theme.outline)
                        GridRow {
                            Text(m.assetClass).frame(maxWidth: .infinity, alignment: .leading)
                            Text("\(num(m.from))%")
                            Text("\(num(m.to))%").fontWeight(.bold)
                        }
                    }
                }
            }
        case let .ticket(ticketId, kind, state):
            ChatCard {
                HStack(spacing: 8) {
                    Text(ticketId).font(.body.monospaced().bold())
                    Text(kind.capitalizedFirst).foregroundStyle(Theme.onSurfaceVariant)
                    Badge(value: state)
                }
                Button("Where is it?") { actions.send("Check ticket \(ticketId)") }
                    .buttonStyle(.bordered)
                    .disabled(off)
                    .padding(.top, 4)
            }
        case let .chips(options):
            ChipRow(options: options, enabled: !off, onClick: actions.send)
        case let .valuations(count, total):
            ChatCard {
                Text("Valued \(count) holdings").font(.caption.weight(.medium)).foregroundStyle(Theme.onSurfaceVariant)
                Text(usd(total)).font(.system(size: 22, weight: .bold))
            }
        case .unknown:
            EmptyView()
        }
    }
}

/// A card box (.ccard): surface, border, 12 pt corners, at most 460 pt wide.
struct ChatCard<Content: View>: View {
    var border: Color = Theme.outline
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 4) { content }
            .padding(12)
            .frame(maxWidth: 460, alignment: .leading)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(border))
            .shadow(color: .black.opacity(0.06), radius: 1, y: 1)
    }
}

private struct CardTitle: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text).font(.system(size: 15, weight: .bold)).padding(.bottom, 4)
    }
}

/// "Add $250.00 to my account." or "Withdraw $250.00 from my account." (SPEC 3.3).
func transferMessage(withdraw: Bool, amount: Double) -> String {
    let money = "$" + String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), amount)
    return withdraw ? "Withdraw \(money) from my account." : "Add \(money) to my account."
}

private struct TransferForm: View {
    let actions: CardActions
    @State private var withdraw = false
    @State private var amount = "250"

    var body: some View {
        let value = Double(amount.trimmingCharacters(in: .whitespaces))
        let ok = value.map { $0.isFinite && $0 > 0 } ?? false
        ChatCard {
            CardTitle("Transfer money")
            Picker("Direction", selection: $withdraw) {
                Text("Add money").tag(false)
                Text("Withdraw").tag(true)
            }
            .pickerStyle(.segmented)
            VStack(alignment: .leading, spacing: 4) {
                Text("Amount (USD)").font(.caption).foregroundStyle(Theme.onSurfaceVariant)
                TextField("Amount (USD)", text: $amount)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.plain)
                    .padding(.horizontal, 10)
                    .frame(minHeight: 40)
                    .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.outline))
            }
            .padding(.top, 8)
            Button {
                if ok, let value { actions.send(transferMessage(withdraw: withdraw, amount: value)) }
            } label: {
                Text("\(withdraw ? "Withdraw" : "Add") \(ok ? usd(value) : "")".trimmingCharacters(in: .whitespaces))
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .disabled(!ok || actions.disabled)
            .padding(.top, 8)
        }
    }
}

private struct ConfirmCard: View {
    let kind: String
    let title: String
    let lines: [String]
    let actions: CardActions

    var body: some View {
        let live = actions.confirmLive && !actions.disabled
        ChatCard(border: actions.confirmLive ? Theme.primary : Theme.outline) {
            HStack(spacing: 8) {
                Text(title).font(.system(size: 15, weight: .bold))
                Badge(value: "pending", text: kind.capitalizedFirst)
            }
            .padding(.bottom, 4)
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                Text("•  \(line)").foregroundStyle(Theme.onSurfaceVariant).padding(.leading, 4)
            }
            HStack(spacing: 8) {
                Button("Confirm") { actions.send("Confirm") }.buttonStyle(.borderedProminent)
                Button("Cancel") { actions.send("Cancel") }.buttonStyle(.bordered)
            }
            .disabled(!live)
            .padding(.top, 8)
        }
        .opacity(actions.confirmLive ? 1 : 0.75)
    }
}
