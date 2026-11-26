import CoreFoundation
import Foundation

/// A lossless JSON value for the relay wire protocol.
///
/// Integer tokens are retained as normalized decimal strings so values above
/// `Double`'s exact range are never rounded. Finite non-integer numbers use
/// `Double`, matching Python's `json.loads`/`json.dumps` numeric model.
public enum RelayJSON: Equatable, Sendable {
    case null
    case bool(Bool)
    /// A normalized JSON integer: zero or an optional minus followed by a
    /// non-zero decimal digit and zero or more digits. `-0` is normalized to `0`.
    case integer(String)
    case number(Double)
    case string(String)
    case array([RelayJSON])
    case object([String: RelayJSON])

    public static func int(_ value: Int) -> RelayJSON {
        .integer(String(value))
    }

    public static func int64(_ value: Int64) -> RelayJSON {
        .integer(String(value))
    }

    public static func uint(_ value: UInt64) -> RelayJSON {
        .integer(String(value))
    }

    public static func foundation(_ value: Any) -> RelayJSON? {
        switch value {
        case is NSNull:
            return .null
        case let value as String:
            return .string(value)
        case let value as NSNumber:
            if CFGetTypeID(value) == CFBooleanGetTypeID() {
                return .bool(value.boolValue)
            }
            let type = String(cString: value.objCType)
            switch type.first {
            case "q", "i", "s", "c", "Q":
                if type == "Q", value.uint64Value > UInt64(Int64.max) {
                    return .uint(value.uint64Value)
                }
                return .integer(String(value.int64Value))
            default:
                let number = value.doubleValue
                return number.isFinite ? .number(number) : nil
            }
        case let value as [Any]:
            var values = [RelayJSON]()
            for item in value {
                guard let converted = Self.foundation(item) else { return nil }
                values.append(converted)
            }
            return .array(values)
        case let value as [String: Any]:
            var result: [String: RelayJSON] = [:]
            for (key, item) in value {
                guard let converted = Self.foundation(item) else { return nil }
                result[key] = converted
            }
            return .object(result)
        default:
            return nil
        }
    }

    public var objectValue: [String: RelayJSON]? {
        if case .object(let value) = self { return value }
        return nil
    }

    public var arrayValue: [RelayJSON]? {
        if case .array(let value) = self { return value }
        return nil
    }

    public subscript(key: String) -> RelayJSON? {
        guard case .object(let value) = self else { return nil }
        return value[key]
    }

    public func canonicalData(maxBytes: Int = RelayWire.maxMessageBytes) throws -> Data {
        try RelayCanonical.encode(self, maxBytes: maxBytes)
    }

    public func canonicalString(maxBytes: Int = RelayWire.maxMessageBytes) throws -> String {
        let data = try canonicalData(maxBytes: maxBytes)
        guard let text = String(data: data, encoding: .utf8) else {
            throw RelayError.validation("canonical JSON is not UTF-8")
        }
        return text
    }

    public static func parse(_ data: Data, maxBytes: Int = RelayWire.maxMessageBytes) throws -> RelayJSON {
        try RelayJSONParser.parse(data, maxBytes: maxBytes)
    }

    public static func parse(_ text: String, maxBytes: Int = RelayWire.maxMessageBytes) throws -> RelayJSON {
        guard let data = text.data(using: .utf8) else {
            throw RelayError.validation("JSON must be UTF-8")
        }
        return try parse(data, maxBytes: maxBytes)
    }
}

private enum RelayCanonical {
    static func encode(_ value: RelayJSON, maxBytes: Int) throws -> Data {
        guard maxBytes > 0 else {
            throw RelayError.validation("maxBytes must be a positive integer")
        }
        var output = [UInt8]()
        output.reserveCapacity(256)
        try append(value, depth: 0, to: &output)
        guard output.count <= maxBytes else {
            throw RelayError.validation("canonical JSON exceeds the size limit")
        }
        return Data(output)
    }

    private static func append(_ value: RelayJSON, depth: Int, to output: inout [UInt8]) throws {
        guard depth <= RelayWire.maxJSONDepth else {
            throw RelayError.validation("JSON nesting is too deep")
        }
        switch value {
        case .null:
            output.append(contentsOf: Array("null".utf8))
        case .bool(let value):
            output.append(contentsOf: Array((value ? "true" : "false").utf8))
        case .integer(let token):
            guard isNormalizedInteger(token) else {
                throw RelayError.validation("invalid normalized JSON integer")
            }
            output.append(contentsOf: token.utf8)
        case .number(let value):
            guard value.isFinite else {
                throw RelayError.validation("non-finite JSON numbers are not allowed")
            }
            output.append(contentsOf: pythonFloatString(value).utf8)
        case .string(let value):
            appendString(value, to: &output)
        case .array(let values):
            output.append(91) // [
            for (index, item) in values.enumerated() {
                if index > 0 { output.append(44) }
                try append(item, depth: depth + 1, to: &output)
            }
            output.append(93) // ]
        case .object(let object):
            output.append(123) // {
            let keys = object.keys.sorted {
                $0.unicodeScalars.lexicographicallyPrecedes($1.unicodeScalars)
            }
            for (index, key) in keys.enumerated() {
                if index > 0 { output.append(44) }
                appendString(key, to: &output)
                output.append(58) // :
                try append(object[key]!, depth: depth + 1, to: &output)
            }
            output.append(125) // }
        }
    }

    private static func appendString(_ value: String, to output: inout [UInt8]) {
        output.append(34) // "
        for scalar in value.unicodeScalars {
            switch scalar.value {
            case 0x22: output.append(contentsOf: Array("\\\"".utf8))
            case 0x5C: output.append(contentsOf: Array("\\\\".utf8))
            case 0x08: output.append(contentsOf: Array("\\b".utf8))
            case 0x09: output.append(contentsOf: Array("\\t".utf8))
            case 0x0A: output.append(contentsOf: Array("\\n".utf8))
            case 0x0C: output.append(contentsOf: Array("\\f".utf8))
            case 0x0D: output.append(contentsOf: Array("\\r".utf8))
            0..<0x20:
                let hex = String(format: "%04x", scalar.value)
                output.append(contentsOf: Array("\\u".utf8))
                output.append(contentsOf: hex.utf8)
            default:
                output.append(contentsOf: String(scalar).utf8)
            }
        }
        output.append(34) // "
    }

    private static func isNormalizedInteger(_ token: String) -> Bool {
        if token == "0" { return true }
        let bytes = Array(token.utf8)
        guard !bytes.isEmpty else { return false }
        let digitStart: Int
        if bytes[0] == 45 { // -
            guard bytes.count > 1, bytes[1] >= 49 && bytes[1] <= 57 else { return false }
            digitStart = 2
        } else {
            guard bytes[0] >= 49 && bytes[0] <= 57 else { return false }
            digitStart = 1
        }
        return bytes.dropFirst(digitStart).allSatisfy { $0 >= 48 && $0 <= 57 }
    }

    /// Python's `repr(Double)` uses a shortest round-tripping decimal. Swift's
    /// `Double.description` uses the same shortest representation; normalize
    /// exponent spelling to Python's mandatory sign and two exponent digits.
    static func pythonFloatString(_ value: Double) -> String {
        var text = String(value)
        guard let eIndex = text.firstIndex(where: { $0 == "e" || $0 == "E" }) else {
            if !text.contains(".") { text += ".0" }
            return text
        }
        let mantissa = String(text[..<eIndex])
        let exponentText = String(text[text.index(after: eIndex)...])
        var exponent = Int(exponentText) ?? 0
        let sign = exponent < 0 ? "-" : "+"
        exponent = abs(exponent)
        var exponentDigits = String(exponent)
        if exponentDigits.count < 2 { exponentDigits = "0" + exponentDigits }
        var normalizedMantissa = mantissa
        if normalizedMantissa.hasSuffix(".0") {
            normalizedMantissa.removeLast(2)
        }
        return normalizedMantissa + "e" + sign + exponentDigits
    }
}

private struct RelayJSONParser {
    let bytes: [UInt8]
    var index = 0

    static func parse(_ data: Data, maxBytes: Int) throws -> RelayJSON {
        guard maxBytes > 0 else {
            throw RelayError.validation("maxBytes must be a positive integer")
        }
        guard data.count <= maxBytes else {
            throw RelayError.validation("JSON message exceeds the size limit")
        }
        guard String(data: data, encoding: .utf8) != nil else {
            throw RelayError.validation("JSON must be UTF-8")
        }
        var parser = RelayJSONParser(bytes: Array(data))
        parser.skipWhitespace()
        let value = try parser.parseValue(depth: 0)
        parser.skipWhitespace()
        guard parser.index == parser.bytes.count else {
            throw RelayError.validation("invalid JSON message")
        }
        // Canonicalization applies the same post-parse depth, size, and finite
        // number checks as the Python parser.
        _ = try value.canonicalData(maxBytes: maxBytes)
        return value
    }

    private mutating func parseValue(depth: Int) throws -> RelayJSON {
        guard depth <= RelayWire.maxJSONDepth else {
            throw RelayError.validation("JSON nesting is too deep")
        }
        skipWhitespace()
        guard index < bytes.count else {
            throw RelayError.validation("invalid JSON message")
        }
        switch bytes[index] {
        case 110:
            try expectLiteral(Array("null".utf8))
            return .null
        case 116:
            try expectLiteral(Array("true".utf8))
            return .bool(true)
        case 102:
            try expectLiteral(Array("false".utf8))
            return .bool(false)
        case 34: return .string(try parseString())
        case 91: return try parseArray(depth: depth)
        case 123: return try parseObject(depth: depth)
        case 45, 48...57: return try parseNumber()
        default: throw RelayError.validation("invalid JSON message")
        }
    }

    private mutating func parseArray(depth: Int) throws -> RelayJSON {
        index += 1
        skipWhitespace()
        var values = [RelayJSON]()
        if consume(93) { return .array(values) }
        while true {
            values.append(try parseValue(depth: depth + 1))
            skipWhitespace()
            if consume(93) { return .array(values) }
            guard consume(44) else { throw RelayError.validation("invalid JSON message") }
        }
    }

    private mutating func parseObject(depth: Int) throws -> RelayJSON {
        index += 1
        skipWhitespace()
        var values = [String: RelayJSON]()
        if consume(125) { return .object(values) }
        while true {
            guard index < bytes.count, bytes[index] == 34 else {
                throw RelayError.validation("invalid JSON message")
            }
            let key = try parseString()
            guard values[key] == nil else {
                throw RelayError.validation("duplicate JSON object key")
            }
            skipWhitespace()
            guard consume(58) else { throw RelayError.validation("invalid JSON message") }
            values[key] = try parseValue(depth: depth + 1)
            skipWhitespace()
            if consume(125) { return .object(values) }
            guard consume(44) else { throw RelayError.validation("invalid JSON message") }
            skipWhitespace()
        }
    }

    private mutating func parseString() throws -> String {
        index += 1 // opening quote
        var output = [UInt8]()
        while index < bytes.count {
            let byte = bytes[index]
            index += 1
            if byte == 34 {
                guard let value = String(bytes: output, encoding: .utf8) else {
                    throw RelayError.validation("JSON must be UTF-8")
                }
                return value
            }
            if byte < 0x20 {
                throw RelayError.validation("invalid JSON message")
            }
            if byte != 0x5C {
                output.append(byte)
                continue
            }
            guard index < bytes.count else { throw RelayError.validation("invalid JSON message") }
            let escape = bytes[index]
            index += 1
            switch escape {
            case 34: output.append(34)
            case 92: output.append(92)
            case 47: output.append(47)
            case 98: output.append(8)
            case 102: output.append(12)
            case 110: output.append(10)
            case 114: output.append(13)
            case 116: output.append(9)
            case 117:
                let first = try parseHexQuad()
                let scalarValue: UInt32
                if first >= 0xD800 && first <= 0xDBFF {
                    guard index + 1 < bytes.count, bytes[index] == 92, bytes[index + 1] == 117 else {
                        throw RelayError.validation("invalid Unicode surrogate pair")
                    }
                    index += 2
                    let second = try parseHexQuad()
                    guard second >= 0xDC00 && second <= 0xDFFF else {
                        throw RelayError.validation("invalid Unicode surrogate pair")
                    }
                    scalarValue = 0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00)
                } else {
                    guard first < 0xDC00 || first > 0xDFFF else {
                        throw RelayError.validation("invalid Unicode surrogate pair")
                    }
                    scalarValue = first
                }
                guard let scalar = Unicode.Scalar(scalarValue) else {
                    throw RelayError.validation("invalid Unicode scalar")
                }
                output.append(contentsOf: String(scalar).utf8)
            default:
                throw RelayError.validation("invalid JSON message")
            }
        }
        throw RelayError.validation("invalid JSON message")
    }

    private mutating func parseHexQuad() throws -> UInt32 {
        guard index + 4 <= bytes.count else { throw RelayError.validation("invalid JSON message") }
        var value: UInt32 = 0
        for _ in 0..<4 {
            let digit = bytes[index]
            index += 1
            let nibble: UInt32
            switch digit {
            case 48...57: nibble = UInt32(digit - 48)
            case 65...70: nibble = UInt32(digit - 65 + 10)
            case 97...102: nibble = UInt32(digit - 97 + 10)
            default: throw RelayError.validation("invalid JSON message")
            }
            value = (value << 4) | nibble
        }
        return value
    }

    private mutating func parseNumber() throws -> RelayJSON {
        let start = index
        consume(45)
        guard index < bytes.count else { throw RelayError.validation("invalid JSON message") }
        if bytes[index] == 48 {
            index += 1
            if index < bytes.count, bytes[index] >= 48 && bytes[index] <= 57 {
                throw RelayError.validation("invalid JSON message")
            }
        } else {
            guard bytes[index] >= 49 && bytes[index] <= 57 else {
                throw RelayError.validation("invalid JSON message")
            }
            consumeDigits()
        }
        var isInteger = true
        if index < bytes.count, bytes[index] == 46 {
            isInteger = false
            index += 1
            guard index < bytes.count, bytes[index] >= 48 && bytes[index] <= 57 else {
                throw RelayError.validation("invalid JSON message")
            }
            consumeDigits()
        }
        if index < bytes.count, bytes[index] == 101 || bytes[index] == 69 {
            isInteger = false
            index += 1
            if index < bytes.count, bytes[index] == 43 || bytes[index] == 45 { index += 1 }
            guard index < bytes.count, bytes[index] >= 48 && bytes[index] <= 57 else {
                throw RelayError.validation("invalid JSON message")
            }
            consumeDigits()
        }
        let token = String(bytes: bytes[start..<index], encoding: .utf8)!
        if isInteger {
            return .integer(token == "-0" ? "0" : token)
        }
        guard let number = Double(token), number.isFinite else {
            throw RelayError.validation("non-finite JSON numbers are not allowed")
        }
        return .number(number)
    }

    private mutating func expectLiteral(_ literal: [UInt8]) throws {
        guard index + literal.count <= bytes.count,
              Array(bytes[index..<(index + literal.count)]) == literal else {
            throw RelayError.validation("invalid JSON message")
        }
        index += literal.count
    }

    private mutating func consumeDigits() {
        while index < bytes.count, bytes[index] >= 48 && bytes[index] <= 57 { index += 1 }
    }

    private mutating func skipWhitespace() {
        while index < bytes.count {
            switch bytes[index] {
            case 9, 10, 13, 32: index += 1
            default: return
            }
        }
    }

    private mutating func consume(_ byte: UInt8) -> Bool {
        guard index < bytes.count, bytes[index] == byte else { return false }
        index += 1
        return true
    }
}
