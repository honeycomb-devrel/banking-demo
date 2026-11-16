// The web app's palette (demo-system/web/src/styles/app.css), light and dark by system setting, as in the Android app
// (ui/Theme.kt).
import SwiftUI
import UIKit

enum Theme {
    static let primary = dynamic(light: 0x0B5FFF, dark: 0x5B92FF)
    static let primaryContainer = dynamic(light: 0xE3ECFF, dark: 0x1B2B4D)
    static let background = dynamic(light: 0xF4F6FA, dark: 0x0E131B)
    static let surface = dynamic(light: 0xFFFFFF, dark: 0x171E29)
    static let onSurface = dynamic(light: 0x16202F, dark: 0xE8EDF5)
    static let onSurfaceVariant = dynamic(light: 0x566176, dark: 0xA0ABBD)
    static let outline = dynamic(light: 0xD9DFEB, dark: 0x2E394C)
    static let error = dynamic(light: 0xB3261E, dark: 0xFF8B82)
    static let errorContainer = dynamic(light: 0xFDE4E1, dark: 0x421A18)

    /// Avatar and badge color of a role (--role-* in app.css).
    static func roleColor(_ role: Role) -> Color {
        switch role {
        case .customer: dynamic(light: 0x0B5FFF, dark: 0x7AA5FF)
        case .support: dynamic(light: 0x0F7A3D, dark: 0x5FD68D)
        case .operations: dynamic(light: 0xB45309, dark: 0xF1A85A)
        case .compliance: dynamic(light: 0x7E3FBF, dark: 0xC79AF0)
        }
    }

    /// Donut and legend color of an asset class (--c-* in app.css).
    static func assetColor(_ assetClass: String) -> Color {
        switch assetClass {
        case "Stocks": dynamic(light: 0x2F6BFF, dark: 0x6B9BFF)
        case "Bonds": dynamic(light: 0x12A594, dark: 0x3CC9B8)
        case "Cash": dynamic(light: 0x8B95A7, dark: 0x9AA5B8)
        case "Real Estate": dynamic(light: 0xE08A1E, dark: 0xF0A444)
        case "Commodities": dynamic(light: 0xB04AD6, dark: 0xCF84EA)
        default: .gray
        }
    }

    /// Same labels as the web app (components/Layout.tsx).
    static func roleLabel(_ role: Role) -> String {
        switch role {
        case .customer: "Account holder"
        case .support: "Support"
        case .operations: "Operations"
        case .compliance: "Compliance"
        }
    }

    private static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? rgb(dark) : rgb(light) })
    }

    private static func rgb(_ v: UInt32) -> UIColor {
        UIColor(red: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255, blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }
}
