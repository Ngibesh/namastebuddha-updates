import Foundation

public enum RelayPayloadKind: String, Sendable {
    case identifier
    case text
    case date
    case id
    case money
    case positiveMoney = "positive_money"
}

public struct RelayPayloadField: Equatable, Sendable {
    public let kind: RelayPayloadKind
    public let required: Bool
    public let maximum: Int

    public init(kind: RelayPayloadKind, required: Bool = false, maximum: Int = RelayWire.maxTextLength) {
        self.kind = kind
        self.required = required
        self.maximum = maximum
    }
}

/// The complete v1 create-only payload contract. Unknown fields are rejected.
public enum RelayPayloads {
    public static let schemas: [String: [String: RelayPayloadField]] = [
        "student": [
            "admission_no": RelayPayloadField(kind: .identifier, required: true, maximum: 64),
            "name": RelayPayloadField(kind: .text, required: true, maximum: 200),
            "admission_date": RelayPayloadField(kind: .date, required: true),
            "father_name": RelayPayloadField(kind: .text, maximum: 200),
            "phone": RelayPayloadField(kind: .text, maximum: 32),
            "email": RelayPayloadField(kind: .text, maximum: 254),
            "address": RelayPayloadField(kind: .text, maximum: 500),
            "license_category": RelayPayloadField(kind: .text, maximum: 64),
        ],
        "enrollment": [
            "student_id": RelayPayloadField(kind: .id, required: true),
            "course_id": RelayPayloadField(kind: .id, required: true),
            "start_date": RelayPayloadField(kind: .date, required: true),
            "fee": RelayPayloadField(kind: .money),
            "discount": RelayPayloadField(kind: .money),
        ],
        "payment": [
            "student_id": RelayPayloadField(kind: .id, required: true),
            "amount": RelayPayloadField(kind: .positiveMoney, required: true),
            "date": RelayPayloadField(kind: .date, required: true),
            "course_id": RelayPayloadField(kind: .id),
            "method": RelayPayloadField(kind: .text, maximum: 32),
            "receipt_no": RelayPayloadField(kind: .identifier, maximum: 64),
        ],
        "billing": [
            "invoice_no": RelayPayloadField(kind: .identifier, required: true, maximum: 64),
            "student_id": RelayPayloadField(kind: .id, required: true),
            "amount": RelayPayloadField(kind: .positiveMoney, required: true),
            "date": RelayPayloadField(kind: .date, required: true),
            "discount": RelayPayloadField(kind: .money),
            "tax": RelayPayloadField(kind: .money),
            "method": RelayPayloadField(kind: .text, maximum: 32),
        ],
    ]

    public static func validate(
        entity: String,
        payload: [String: RelayJSON],
        maxBytes: Int = RelayWire.maxPayloadBytes
    ) throws -> [String: RelayJSON] {
        guard RelayWire.createEntities.contains(entity), let schema = schemas[entity] else {
            throw RelayError.authorization("unknown payload entity", code: "entity_not_allowed")
        }
        _ = try RelayWire.canonicalData(.object(payload), maxBytes: maxBytes)
        let required = Set(schema.filter { $0.value.required }.map { $0.key })
        try RelayValidation.fields(payload, required: required, optional: Set(schema.keys))
        var result: [String: RelayJSON] = [:]
        for name in payload.keys.sorted() {
            let value = payload[name]!
            let rule = schema[name]!
            switch rule.kind {
            case .identifier:
                let text = try RelayValidation.identifier(value, name)
                guard text.utf8.count <= rule.maximum else {
                    throw RelayError.validation("\(name) exceeds its length limit")
                }
                result[name] = .string(text)
            case .text:
                result[name] = .string(try RelayValidation.text(value, name, maximum: rule.maximum))
            case .date:
                result[name] = .string(try RelayValidation.date(value, name))
            case .id:
                result[name] = .int(Int(try RelayValidation.integer(value, name)))
            case .money:
                result[name] = .string(try RelayValidation.money(value, name))
            case .positiveMoney:
                result[name] = .string(try RelayValidation.money(value, name, positive: true))
            }
        }
        _ = try RelayWire.canonicalData(.object(result), maxBytes: maxBytes)
        return result
    }

    public static func validate(entity: String, payload: RelayJSON) throws -> [String: RelayJSON] {
        guard RelayWire.createEntities.contains(entity), schemas[entity] != nil else {
            throw RelayError.authorization("unknown payload entity", code: "entity_not_allowed")
        }
        return try validate(entity: entity, payload: RelayValidation.object(payload, maxBytes: RelayWire.maxPayloadBytes))
    }
}
