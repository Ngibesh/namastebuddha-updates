import Foundation

enum RelayValidation {
    static func object(
        _ value: RelayJSON,
        name: String = "wire object",
        maxBytes: Int = RelayWire.maxMessageBytes
    ) throws -> [String: RelayJSON] {
        guard case .object(let object) = value else {
            throw RelayError.validation("\(name) must be a JSON object")
        }
        _ = try RelayWire.canonicalData(value, maxBytes: maxBytes)
        return object
    }

    static func fields(
        _ object: [String: RelayJSON],
        required: Set<String>,
        optional: Set<String> = []
    ) throws {
        let allowed = required.union(optional)
        guard required.isSubset(of: object.keys) else {
            throw RelayError.validation("missing required field")
        }
        guard Set(object.keys).isSubset(of: allowed) else {
            throw RelayError.validation("unknown field")
        }
    }

    static func string(_ value: RelayJSON, _ name: String) throws -> String {
        guard case .string(let text) = value else {
            throw RelayError.validation("\(name) must be a string")
        }
        return text
    }

    static func text(
        _ value: RelayJSON,
        _ name: String,
        maximum: Int = RelayWire.maxTextLength
    ) throws -> String {
        guard case .string(let text) = value else {
            throw RelayError.validation("\(name) must be a non-empty trimmed string")
        }
        return try textValue(text, name, maximum: maximum)
    }

    static func textValue(
        _ text: String,
        _ name: String,
        maximum: Int = RelayWire.maxTextLength
    ) throws -> String {
        let scalars = Array(text.unicodeScalars)
        guard !scalars.isEmpty,
              !isPythonWhitespace(scalars[0]),
              !isPythonWhitespace(scalars[scalars.count - 1]),
              scalars.count <= maximum,
              !scalars.contains(where: { $0.value < 32 || $0.value == 127 }) else {
            throw RelayError.validation("\(name) must be a non-empty trimmed bounded string")
        }
        return text
    }

    static func identifier(_ value: RelayJSON, _ name: String) throws -> String {
        guard case .string(let text) = value, isIdentifier(text) else {
            throw RelayError.validation("\(name) has an invalid identifier format")
        }
        return text
    }

    static func identifierValue(_ text: String, _ name: String) throws -> String {
        guard isIdentifier(text) else {
            throw RelayError.validation("\(name) has an invalid identifier format")
        }
        return text
    }

    static func integer(
        _ value: RelayJSON,
        _ name: String,
        minimum: Int64 = 1,
        maximum: Int64 = Int64(RelayWire.maxDatabaseID)
    ) throws -> Int64 {
        guard case .integer(let token) = value,
              let number = Int64(token),
              number >= minimum,
              number <= maximum else {
            throw RelayError.validation("\(name) must be an integer in the allowed range")
        }
        return number
    }

    static func integerValue(
        _ value: Int64,
        _ name: String,
        minimum: Int64 = 1,
        maximum: Int64 = Int64(RelayWire.maxDatabaseID)
    ) throws -> Int64 {
        guard value >= minimum && value <= maximum else {
            throw RelayError.validation("\(name) is outside its allowed range")
        }
        return value
    }

    static func boolean(_ value: RelayJSON, _ name: String) throws -> Bool {
        guard case .bool(let boolean) = value else {
            throw RelayError.validation("\(name) must be a boolean")
        }
        return boolean
    }

    static func booleanValue(_ value: Bool, _ name: String) throws -> Bool {
        value
    }

    static func hash(_ value: RelayJSON, _ name: String) throws -> String {
        guard case .string(let text) = value, isHash(text) else {
            throw RelayError.validation("\(name) must be a SHA-256 content identifier")
        }
        return text
    }

    static func hashValue(_ text: String, _ name: String) throws -> String {
        guard isHash(text) else {
            throw RelayError.validation("\(name) must be a SHA-256 content identifier")
        }
        return text
    }

    static func signature(_ value: RelayJSON, _ name: String = "signature") throws -> String {
        guard case .string(let text) = value, text.isEmpty || isSignature(text) else {
            throw RelayError.validation("\(name) must be a lowercase HMAC-SHA256 hex digest")
        }
        return text
    }

    static func signatureValue(_ text: String, _ name: String = "signature") throws -> String {
        guard text.isEmpty || isSignature(text) else {
            throw RelayError.validation("\(name) must be a lowercase HMAC-SHA256 hex digest")
        }
        return text
    }

    static func timestamp(_ value: RelayJSON, _ name: String) throws -> String {
        guard case .string(let text) = value, isTimestamp(text) else {
            throw RelayError.validation("\(name) must be a valid UTC timestamp")
        }
        return text
    }

    static func timestampValue(_ text: String, _ name: String) throws -> String {
        guard isTimestamp(text) else {
            throw RelayError.validation("\(name) must be a valid UTC timestamp")
        }
        return text
    }

    static func date(_ value: RelayJSON, _ name: String) throws -> String {
        guard case .string(let text) = value, isDate(text) else {
            throw RelayError.validation("\(name) must be a valid ISO date")
        }
        return text
    }

    static func unixSeconds(
        _ value: RelayJSON,
        _ name: String
    ) throws -> Int64 {
        try integer(value, name, minimum: 0, maximum: RelayWire.maxUnixSeconds)
    }

    static func unixSecondsValue(
        _ value: Int64,
        _ name: String
    ) throws -> Int64 {
        try integerValue(value, name, minimum: 0, maximum: RelayWire.maxUnixSeconds)
    }

    static func utcTimestamp(_ seconds: Int64) throws -> String {
        _ = try unixSecondsValue(seconds, "timestamp")
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss'Z'"
        guard let text = formatter.string(from: Date(timeIntervalSince1970: Double(seconds))),
              isTimestamp(text) else {
            throw RelayError.validation("timestamp is outside the supported range")
        }
        return text
    }

    static func timestampSeconds(_ text: String) throws -> Int64 {
        guard isTimestamp(text) else {
            throw RelayError.validation("timestamp must be a valid UTC timestamp")
        }
        let bytes = Array(text.utf8)
        func digits(_ range: Range<Int>) -> Int {
            bytes[range].reduce(0) { ($0 * 10) + Int($1 - 48) }
        }
        let year = digits(0..<4)
        let month = digits(5..<7)
        let day = digits(8..<10)
        let hour = digits(11..<13)
        let minute = digits(14..<16)
        let second = digits(17..<19)
        return Int64(daysFromCivil(year: year, month: month, day: day) * 86_400
            + hour * 3_600 + minute * 60 + second)
    }

    static func money(_ value: RelayJSON, _ name: String, positive: Bool = false) throws -> String {
        guard case .string(let text) = value, isMoney(text), (!positive || text != "0.00") else {
            throw RelayError.validation("\(name) must be a bounded decimal string with exactly two decimal places")
        }
        return text
    }

    static func moneyValue(_ text: String, _ name: String, positive: Bool = false) throws -> String {
        guard isMoney(text), (!positive || text != "0.00") else {
            throw RelayError.validation("\(name) must be a bounded decimal string with exactly two decimal places")
        }
        return text
    }

    static func isIdentifier(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        guard !bytes.isEmpty, bytes.count <= 128,
              isAlphaNumeric(bytes[0]) else { return false }
        return bytes.dropFirst().allSatisfy(isIdentifierByte)
    }

    static func isHash(_ text: String) -> Bool {
        text.hasPrefix("sha256:") && isLowerHex(text.dropFirst(7)) && text.utf8.count == 71
    }

    static func isSignature(_ text: String) -> Bool {
        isLowerHex(text) && text.utf8.count == 64
    }

    static func isTimestamp(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        guard bytes.count == 20,
              digits(bytes, 0..<4), bytes[4] == 45,
              digits(bytes, 5..<7), bytes[7] == 45,
              digits(bytes, 8..<10), bytes[10] == 84,
              digits(bytes, 11..<13), bytes[13] == 58,
              digits(bytes, 14..<16), bytes[16] == 58,
              digits(bytes, 17..<19), bytes[19] == 90 else { return false }
        return isDateComponents(
            year: decimal(bytes, 0..<4),
            month: decimal(bytes, 5..<7),
            day: decimal(bytes, 8..<10)
        ) && decimal(bytes, 11..<13) <= 23
            && decimal(bytes, 14..<16) <= 59
            && decimal(bytes, 17..<19) <= 59
    }

    static func isDate(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        guard bytes.count == 10,
              digits(bytes, 0..<4), bytes[4] == 45,
              digits(bytes, 5..<7), bytes[7] == 45,
              digits(bytes, 8..<10) else { return false }
        return isDateComponents(
            year: decimal(bytes, 0..<4),
            month: decimal(bytes, 5..<7),
            day: decimal(bytes, 8..<10)
        )
    }

    private static func isDateComponents(year: Int, month: Int, day: Int) -> Bool {
        guard year >= 1 && year <= 9999, month >= 1 && month <= 12, day >= 1 else { return false }
        let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
        let days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        return day <= days[month - 1]
    }

    private static func isMoney(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        guard bytes.count >= 4, bytes[bytes.count - 3] == 46,
              bytes[bytes.count - 2] >= 48 && bytes[bytes.count - 2] <= 57,
              bytes[bytes.count - 1] >= 48 && bytes[bytes.count - 1] <= 57 else { return false }
        let whole = bytes.dropLast(3)
        guard whole.count >= 1 && whole.count <= 12 else { return false }
        if whole.count > 1 {
            guard whole[whole.startIndex] >= 49 && whole[whole.startIndex] <= 57 else { return false }
        }
        return whole.allSatisfy({ $0 >= 48 && $0 <= 57 })
    }

    private static func isPythonWhitespace(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar.value {
        case 0x09...0x0D, 0x1C...0x20, 0x85, 0xA0, 0x1680,
             0x2000...0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000:
            return true
        default:
            return false
        }
    }

    private static func isAlphaNumeric(_ byte: UInt8) -> Bool {
        (byte >= 48 && byte <= 57) || (byte >= 65 && byte <= 90) || (byte >= 97 && byte <= 122)
    }

    private static func isIdentifierByte(_ byte: UInt8) -> Bool {
        isAlphaNumeric(byte) || byte == 46 || byte == 95 || byte == 58 || byte == 45
    }

    private static func isLowerHex<Bytes: Collection>(_ bytes: Bytes) -> Bool where Bytes.Element == UInt8 {
        bytes.allSatisfy { ($0 >= 48 && $0 <= 57) || ($0 >= 97 && $0 <= 102) }
    }

    private static func isLowerHex(_ text: String) -> Bool {
        text.utf8.allSatisfy { ($0 >= 48 && $0 <= 57) || ($0 >= 97 && $0 <= 102) }
    }

    private static func isLowerHex(_ text: Substring) -> Bool {
        text.utf8.allSatisfy { ($0 >= 48 && $0 <= 57) || ($0 >= 97 && $0 <= 102) }
    }

    private static func digits(_ bytes: [UInt8], _ range: Range<Int>) -> Bool {
        bytes[range].allSatisfy { $0 >= 48 && $0 <= 57 }
    }

    private static func decimal(_ bytes: [UInt8], _ range: Range<Int>) -> Int {
        bytes[range].reduce(0) { ($0 * 10) + Int($1 - 48) }
    }

    private static func daysFromCivil(year: Int, month: Int, day: Int) -> Int {
        var adjustedYear = year
        adjustedYear -= month <= 2 ? 1 : 0
        let era = (adjustedYear >= 0 ? adjustedYear : adjustedYear - 399) / 400
        let yearOfEra = adjustedYear - era * 400
        let shiftedMonth = month + (month > 2 ? -3 : 9)
        let dayOfYear = (153 * shiftedMonth + 2) / 5 + day - 1
        let dayOfEra = yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear
        return era * 146_097 + dayOfEra - 719_468
    }
}
