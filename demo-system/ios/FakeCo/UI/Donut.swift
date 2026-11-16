import SwiftUI

/// The allocation donut with its legend, as the web app's Donut and the Android ui/Donut.kt. Used by the customer
/// home and by the chat's allocation card.
struct Donut: View {
    let items: [AllocationItem]
    var size: CGFloat = 140

    var body: some View {
        HStack(spacing: 16) {
            ZStack {
                ForEach(Array(slices.enumerated()), id: \.offset) { _, s in
                    Circle()
                        .trim(from: s.from, to: s.to)
                        .stroke(Theme.assetColor(s.item.assetClass), style: StrokeStyle(lineWidth: size * 0.18))
                        .rotationEffect(.degrees(-90))
                }
            }
            .frame(width: size * 0.82, height: size * 0.82)
            .frame(width: size, height: size)
            .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 6) {
                ForEach(items, id: \.assetClass) { item in
                    HStack(spacing: 8) {
                        RoundedRectangle(cornerRadius: 2).fill(Theme.assetColor(item.assetClass)).frame(width: 10, height: 10)
                        Text(item.assetClass).font(.subheadline)
                        Spacer(minLength: 4)
                        Text("\(Int(item.percent.rounded()))%").font(.subheadline.monospacedDigit()).foregroundStyle(Theme.onSurfaceVariant)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    private var slices: [(item: AllocationItem, from: CGFloat, to: CGFloat)] {
        let total = max(items.reduce(0) { $0 + max($1.percent, 0) }, 0.0001)
        var at: CGFloat = 0
        return items.map { item in
            let len = CGFloat(max(item.percent, 0) / total)
            defer { at += len }
            return (item, at, at + len)
        }
    }
}
