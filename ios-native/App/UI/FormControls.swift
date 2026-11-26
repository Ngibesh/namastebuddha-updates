import SwiftUI
import UIKit

struct DecimalField: View {
    @EnvironmentObject private var preferences: Preferences
    let title: String
    @Binding var text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            HStack(spacing: 8) {
                Text(preferences.language == .nepali ? "रु" : "Rs")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(NativeTheme.accent)
                TextField("0.00", text: $text)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
        }
    }
}

struct NativeTextField: View {
    let title: String
    @Binding var text: String
    var required: Bool = false
    var multiline: Bool = false
    var keyboard: UIKeyboardType = .default
    var capitalization: TextInputAutocapitalization = .sentences
    var secure: Bool = false
    var content: UITextContentType? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 4) {
                Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                if required { Text("*").foregroundStyle(NativeTheme.accent) }
            }
            Group {
                if secure {
                    SecureField(title, text: $text)
                } else if multiline {
                    TextEditor(text: $text).frame(minHeight: 82)
                } else {
                    TextField(title, text: $text)
                        .keyboardType(keyboard)
                        .textInputAutocapitalization(capitalization)
                        .autocorrectionDisabled()
                        .textContentType(content)
                }
            }
            .padding(.horizontal, multiline ? 8 : 12)
            .padding(.vertical, multiline ? 6 : 10)
            .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.secondary.opacity(0.15)))
        }
    }
}

struct NativeDateField: View {
    let title: String
    @Binding var text: String

    private var date: Binding<Date> {
        Binding(get: { NBDate.parse(text) ?? Date() }, set: { text = NBDate.string($0) })
    }

    var body: some View {
        DatePicker(title, selection: date, displayedComponents: .date)
            .datePickerStyle(.compact)
    }
}

struct NativeTimeField: View {
    let title: String
    @Binding var text: String

    private var time: Binding<Date> {
        Binding(get: {
            let parts = text.split(separator: ":")
            var components = DateComponents()
            components.hour = parts.count > 0 ? Int(parts[0]) : 9
            components.minute = parts.count > 1 ? Int(parts[1]) : 0
            return Calendar.current.date(from: components) ?? Date()
        }, set: {
            let components = Calendar.current.dateComponents([.hour, .minute], from: $0)
            text = String(format: "%02d:%02d", components.hour ?? 9, components.minute ?? 0)
        })
    }

    var body: some View {
        DatePicker(title, selection: time, displayedComponents: .hourAndMinute)
            .datePickerStyle(.compact)
    }
}

enum NBDate {
    static let formatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }()

    static func string(_ date: Date) -> String { formatter.string(from: date) }
    static func parse(_ text: String) -> Date? { formatter.date(from: text) }
}

struct FinancialSummaryRow: View {
    @EnvironmentObject private var preferences: Preferences
    let key: String
    let amount: Decimal
    var emphasized: Bool = false

    var body: some View {
        HStack {
            LocalizedText(key).foregroundStyle(emphasized ? .primary : .secondary)
            Spacer()
            Text(MoneyFormatter.string(amount, language: preferences.language))
                .fontWeight(emphasized ? .bold : .semibold)
                .foregroundStyle(emphasized ? NativeTheme.accent : .primary)
        }
        .font(emphasized ? .body : .callout)
    }
}

struct IdentifiedURL: Identifiable {
    let id = UUID()
    let url: URL
}

struct IdentifiedRecord: Identifiable {
    let id: String
    let record: [String: JSONValue]
}

func identifiedRecords(_ records: [[String: JSONValue]]) -> [IdentifiedRecord] {
    records.enumerated().map { index, record in
        let identifier = record["id"]?.intValue.map(String.init) ?? "row-\(index)"
        return IdentifiedRecord(id: "\(identifier)-\(index)", record: record)
    }
}

struct FormMessage: View {
    let message: String

    var body: some View {
        if !message.isEmpty {
            Label(message, systemImage: "exclamationmark.circle.fill")
                .font(.footnote)
                .foregroundStyle(NativeTheme.accent)
        }
    }
}
