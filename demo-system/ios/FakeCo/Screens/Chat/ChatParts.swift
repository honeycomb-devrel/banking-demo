// Small pieces of the chat, as in the Android app (ui/chat/ChatParts.kt): the web app's status colors and badge,
// message text, and the chip row.
import SwiftUI
import UIKit

/// The web app's --ok, --warn, --bad, --info colors with their soft backgrounds, and the bubble colors (app.css).
enum ChatColors {
    static let ok = dynamic(light: 0x0F7A3D, dark: 0x5FD68D)
    static let okSoft = dynamic(light: 0xDCF5E6, dark: 0x123222)
    static let warn = dynamic(light: 0x8A5A00, dark: 0xF1C35A)
    static let warnSoft = dynamic(light: 0xFDF0CF, dark: 0x3A2D0C)
    static let bad = dynamic(light: 0xB3261E, dark: 0xFF8B82)
    static let badSoft = dynamic(light: 0xFDE4E1, dark: 0x421A18)
    static let info = dynamic(light: 0x14597A, dark: 0x7CC8EC)
    static let infoSoft = dynamic(light: 0xDFF1FA, dark: 0x11303F)
    static let surface2 = dynamic(light: 0xEEF1F7, dark: 0x202938)
    static let bubbleUser = dynamic(light: 0x0B5FFF, dark: 0x3A6FE0)
    static let bubbleSupport = dynamic(light: 0xFFF1D6, dark: 0x3A2F16)
    static let bubbleSupportBorder = dynamic(light: 0xF0C36D, dark: 0x7A5F22)

    private static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? rgb(dark) : rgb(light) })
    }

    private static func rgb(_ v: UInt32) -> UIColor {
        UIColor(red: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255, blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }
}

/// Tone of a status, as TONES in the web's components/ui.tsx.
private let tones: [String: String] = [
    "filled": "ok", "completed": "ok", "ok": "ok", "approved": "ok",
    "pending": "info", "proposed": "info",
    "queued": "accent", "processing": "accent", "running": "accent", "partially_filled": "accent",
    "retrying": "warn", "held": "warn", "tool_timeout_recovered": "warn", "returned": "warn",
    "rejected": "bad", "failed": "bad", "dead_lettered": "bad", "error": "bad",
    "context_overflow": "bad", "agent_bug": "bad",
]

/// "partially_filled" → "Partially filled", like format.ts label().
func statusLabel(_ s: String) -> String {
    s.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: ".", with: " ").capitalizedFirst
}

extension String {
    /// "buy" → "Buy".
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}

struct Badge: View {
    let value: String
    var text: String?

    var body: some View {
        let (fg, bg): (Color, Color) = switch tones[value] {
        case "ok": (ChatColors.ok, ChatColors.okSoft)
        case "warn": (ChatColors.warn, ChatColors.warnSoft)
        case "bad": (ChatColors.bad, ChatColors.badSoft)
        case "info": (ChatColors.info, ChatColors.infoSoft)
        case "accent": (Theme.primary, Theme.primaryContainer)
        default: (Theme.onSurfaceVariant, ChatColors.surface2)
        }
        Text(text ?? statusLabel(value))
            .font(.system(size: 12, weight: .bold))
            .foregroundStyle(fg)
            .lineLimit(1)
            .padding(.horizontal, 9)
            .padding(.vertical, 2)
            .background(bg, in: Capsule())
    }
}

/// Message text: newlines break paragraphs; lines starting with "- " are bullets (web MessageText.tsx).
struct MessageText: View {
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(text.components(separatedBy: "\n").enumerated()), id: \.offset) { _, line in
                if let bullet = Self.bullet(line) {
                    HStack(alignment: .firstTextBaseline, spacing: 0) {
                        Text("•  ")
                        Text(bullet)
                    }
                    .padding(.leading, 4)
                } else if !line.trimmingCharacters(in: .whitespaces).isEmpty {
                    Text(line)
                }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    static func bullet(_ line: String) -> String? {
        guard let m = line.firstMatch(of: #/^\s*[-•]\s+(.*)$/#) else { return nil }
        return String(m.1)
    }
}

/// Pill buttons that send their text (.chips). Every chip has the identifier chat.chip.
struct ChipRow: View {
    let options: [String]
    let enabled: Bool
    var center = false
    let onClick: (String) -> Void

    var body: some View {
        FlowLayout(spacing: 8, center: center) {
            ForEach(options, id: \.self) { o in
                Button { onClick(o) } label: {
                    Text(o)
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(Theme.primary)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 8)
                        .frame(minHeight: 36)
                        .background(Theme.primaryContainer, in: Capsule())
                        .overlay(Capsule().stroke(Theme.primary))
                }
                .buttonStyle(.plain)
                .disabled(!enabled)
                .opacity(enabled ? 1 : 0.5)
                .accessibilityIdentifier("chat.chip")
            }
        }
    }
}

/// Lays children out in rows, wrapping to the next row when one is full (Compose's FlowRow).
struct FlowLayout: Layout {
    var spacing: CGFloat = 8
    var center = false

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = rows(width: proposal.width ?? .infinity, subviews: subviews)
        let width = rows.map(\.width).max() ?? 0
        let height = rows.map(\.height).reduce(0, +) + spacing * CGFloat(max(rows.count - 1, 0))
        return CGSize(width: proposal.width.map { min($0, width) } ?? width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for row in rows(width: bounds.width, subviews: subviews) {
            var x = center ? bounds.minX + (bounds.width - row.width) / 2 : bounds.minX
            for i in row.indices {
                let size = subviews[i].sizeThatFits(.unspecified)
                subviews[i].place(at: CGPoint(x: x, y: y + (row.height - size.height) / 2), proposal: ProposedViewSize(size))
                x += size.width + spacing
            }
            y += row.height + spacing
        }
    }

    private func rows(width: CGFloat, subviews: Subviews) -> [(indices: [Int], width: CGFloat, height: CGFloat)] {
        var rows: [(indices: [Int], width: CGFloat, height: CGFloat)] = []
        for i in subviews.indices {
            var size = subviews[i].sizeThatFits(.unspecified)
            size.width = min(size.width, width)
            if let last = rows.last, last.width + spacing + size.width <= width {
                rows[rows.count - 1].indices.append(i)
                rows[rows.count - 1].width += spacing + size.width
                rows[rows.count - 1].height = max(last.height, size.height)
            } else {
                rows.append(([i], size.width, size.height))
            }
        }
        return rows
    }
}
