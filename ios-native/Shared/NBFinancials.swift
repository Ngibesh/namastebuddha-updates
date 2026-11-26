import Foundation

public enum NBFinancials {
    public static func decimal(_ value: String, locale: Locale = Locale(identifier: "en_US_POSIX")) -> Decimal {
        let cleaned = value.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: ",", with: "")
            .replacingOccurrences(of: "रु", with: "")
            .replacingOccurrences(of: "Rs.", with: "", options: .caseInsensitive)
        return Decimal(string: cleaned, locale: locale) ?? 0
    }

    public static func decimal(_ value: JSONValue?) -> Decimal {
        guard let value else { return 0 }
        if let text = value.stringValue { return decimal(text) }
        guard let number = value.doubleValue, number.isFinite else { return 0 }
        return Decimal(number)
    }

    public static func admission(amount: Decimal, discount: Decimal, advance: Decimal) -> AdmissionFigures {
        let safeAmount = rounded(max(0, amount))
        let safeDiscount = rounded(min(max(0, discount), safeAmount))
        let safeAdvance = rounded(max(0, advance))
        let final = max(0, safeAmount - safeDiscount)
        let paid = min(safeAdvance, final)
        return AdmissionFigures(amount: rounded(safeAmount), discount: rounded(safeDiscount),
                                final: rounded(final), paid: rounded(paid), due: rounded(final - paid))
    }

    public static func invoice(amount: Decimal, additional: Decimal, discount: Decimal,
                               advance: Decimal, paid: Decimal = 0) -> InvoiceFigures {
        let safeAmount = rounded(max(0, amount))
        let safeAdditional = rounded(max(0, additional))
        let safeDiscount = rounded(min(max(0, discount), safeAmount + safeAdditional))
        let final = max(0, safeAmount + safeAdditional - safeDiscount)
        let safePaid = min(max(0, max(rounded(advance), rounded(paid))), final)
        return InvoiceFigures(amount: rounded(safeAmount), additional: rounded(safeAdditional),
                              discount: rounded(safeDiscount), final: rounded(final),
                              paid: rounded(safePaid), due: rounded(final - safePaid), credit: 0)
    }

    public static func projectedPayment(balance: Decimal, amount: Decimal) -> PaymentFigures {
        let safeBalance = rounded(max(0, balance))
        let safeAmount = rounded(max(0, amount))
        let paid = min(safeAmount, safeBalance)
        return PaymentFigures(amount: rounded(safeAmount), applied: rounded(paid),
                              due: rounded(safeBalance - paid), credit: rounded(max(0, safeAmount - safeBalance)))
    }

    public static func rounded(_ value: Decimal) -> Decimal {
        var source = value
        var result = Decimal()
        NSDecimalRound(&result, &source, 2, .plain)
        return result
    }

    public static func jsonNumber(_ value: Decimal) -> JSONValue {
        .number(NSDecimalNumber(decimal: value).doubleValue)
    }
}

public struct AdmissionFigures: Equatable, Sendable {
    public let amount: Decimal
    public let discount: Decimal
    public let final: Decimal
    public let paid: Decimal
    public let due: Decimal
}

public struct InvoiceFigures: Equatable, Sendable {
    public let amount: Decimal
    public let additional: Decimal
    public let discount: Decimal
    public let final: Decimal
    public let paid: Decimal
    public let due: Decimal
    public let credit: Decimal
}

public struct PaymentFigures: Equatable, Sendable {
    public let amount: Decimal
    public let applied: Decimal
    public let due: Decimal
    public let credit: Decimal
}

public enum MoneyFormatter {
    public static func string(_ value: Decimal, language: AppLanguage = .english) -> String {
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: language == .nepali ? "ne_NP" : "en_IN")
        formatter.numberStyle = .decimal
        formatter.minimumFractionDigits = 0
        formatter.maximumFractionDigits = 2
        let amount = formatter.string(from: NSDecimalNumber(decimal: value)) ?? "0"
        return language == .nepali ? "रु \(amount)" : "Rs \(amount)"
    }
}
