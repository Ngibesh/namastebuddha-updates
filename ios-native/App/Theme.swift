import SwiftUI

public enum AppAppearance: String, CaseIterable, Identifiable {
    case system, light, dark
    public var id: String { rawValue }
}

@MainActor
public final class Preferences: ObservableObject {
    @AppStorage("nb.appearance") public var appearanceRaw: String = AppAppearance.system.rawValue
    @AppStorage("nb.language") public var languageRaw: String = AppLanguage.english.rawValue

    public init() {}
    public var appearance: AppAppearance { AppAppearance(rawValue: appearanceRaw) ?? .system }
    public var language: AppLanguage { AppLanguage(rawValue: languageRaw) ?? .english }
    public var colorScheme: ColorScheme? {
        switch appearance {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}

public enum NativeTheme {
    public static let accent = Color(hex: 0xD9252A)
    public static let gold = Color(hex: 0xF2B632)
    public static let navy = Color(hex: 0x12224A)
    public static let success = Color(hex: 0x248A5A)
    public static let warning = Color(hex: 0xC47A10)

    public static func background(_ scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x0D1421) : Color(hex: 0xF3F5F9)
    }

    public static func card(_ scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x182338) : .white
    }
}

public extension Color {
    init(hex: UInt32, alpha: Double = 1) {
        self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255, opacity: alpha)
    }
}

public struct LocalizedText: View {
    @EnvironmentObject private var preferences: Preferences
    let key: String

    public init(_ key: String) { self.key = key }

    public var body: some View {
        Text(verbatim: L10n.string(key, language: preferences.language))
    }
}

public struct NativeCard<Content: View>: View {
    @Environment(\.colorScheme) private var scheme
    private let content: Content

    public init(@ViewBuilder content: () -> Content) { self.content = content() }

    public var body: some View {
        content
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(NativeTheme.card(scheme))
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            .shadow(color: .black.opacity(scheme == .dark ? 0 : 0.06), radius: 12, x: 0, y: 5)
    }
}

public struct SectionHeader: View {
    let title: String
    let systemImage: String

    public init(title: String, systemImage: String) {
        self.title = title
        self.systemImage = systemImage
    }

    public var body: some View {
        HStack(spacing: 8) {
            Image(systemName: systemImage).foregroundStyle(NativeTheme.accent)
            LocalizedText(title).font(.headline)
            Spacer()
        }
    }
}

public struct NativeEmptyState: View {
    private let title: String
    private let symbol: String

    public init(_ title: String, systemImage symbol: String) {
        self.title = title
        self.symbol = symbol
    }

    public var body: some View {
        VStack(spacing: 12) {
            Image(systemName: symbol).font(.largeTitle).foregroundStyle(.secondary)
            Text(title).font(.callout.weight(.semibold)).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 36)
    }
}

public struct OfflineBanner: View {
    @EnvironmentObject private var preferences: Preferences
    let visible: Bool

    public var body: some View {
        if visible {
            HStack(spacing: 8) {
                Image(systemName: "wifi.slash")
                LocalizedText("common.offline").font(.caption.weight(.semibold))
                Spacer()
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(NativeTheme.warning)
        }
    }
}
