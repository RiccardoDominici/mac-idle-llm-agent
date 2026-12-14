import Foundation

typealias JSONObject = [String: Any]

/// Tolerant readers for the JSON the agent's CLI prints: a missing or mistyped key never crashes,
/// it reads as empty.
extension Dictionary where Key == String, Value == Any {
    func string(_ key: String) -> String { self[key] as? String ?? "" }
    func optionalString(_ key: String) -> String? { self[key] as? String }
    func bool(_ key: String) -> Bool { JSONValue.bool(self[key]) ?? false }
    func int(_ key: String) -> Int? { JSONValue.int(self[key]) }
    func object(_ key: String) -> JSONObject { self[key] as? JSONObject ?? [:] }
    func objects(_ key: String) -> [JSONObject] { (self[key] as? [Any] ?? []).compactMap { $0 as? JSONObject } }
    func strings(_ key: String) -> [String] { (self[key] as? [Any] ?? []).compactMap { $0 as? String } }

    /// "model.context_window" → self["model"]["context_window"]; nil when any step is missing.
    func value(atDottedKey key: String) -> Any? {
        var current: Any? = self
        for part in key.split(separator: ".") {
            current = (current as? JSONObject)?[String(part)]
        }
        return current is NSNull ? nil : current
    }
}

enum JSONValue {
    /// The one reader and the one writer of JSON objects: files of the data directory, what goes to
    /// and comes from the agent's command. Anything that is not a JSON object reads as nil.
    static func object(from data: Data) -> JSONObject? {
        (try? JSONSerialization.jsonObject(with: data)) as? JSONObject
    }

    static func object(at file: URL) -> JSONObject? {
        (try? Data(contentsOf: file)).flatMap(object(from:))
    }

    /// `pretty`: indented, keys sorted, for files and text a person reads.
    static func data(_ object: JSONObject, pretty: Bool = false) -> Data? {
        try? JSONSerialization.data(withJSONObject: object,
                                    options: pretty ? [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes] : [])
    }

    /// JSONSerialization gives NSNumber for both booleans and numbers: tell them apart.
    static func isBool(_ value: Any?) -> Bool {
        guard let number = value as? NSNumber else { return false }
        return CFGetTypeID(number) == CFBooleanGetTypeID()
    }

    static func bool(_ value: Any?) -> Bool? { isBool(value) ? (value as? NSNumber)?.boolValue : nil }

    static func int(_ value: Any?) -> Int? {
        guard !isBool(value), let number = value as? NSNumber else { return nil }
        return Int(number.doubleValue.rounded())
    }

    static func double(_ value: Any?) -> Double? {
        guard !isBool(value), let number = value as? NSNumber else { return nil }
        return number.doubleValue
    }

    static func equal(_ a: Any?, _ b: Any?) -> Bool {
        switch (a, b) {
        case (nil, nil): return true
        case (let a?, let b?): return (a as AnyObject).isEqual(b)
        default: return false
        }
    }

    /// Short text for a value shown in a table or as a placeholder: strings as they are,
    /// everything else as compact JSON.
    static func text(_ value: Any?) -> String {
        switch value {
        case nil, is NSNull: return ""
        case let string as String: return string
        case let number as NSNumber:
            return isBool(number) ? (number.boolValue ? "true" : "false") : number.stringValue
        case let value?:
            guard JSONSerialization.isValidJSONObject(value),
                  let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .withoutEscapingSlashes])
            else { return "\(value)" }
            return String(decoding: data, as: UTF8.self)
        }
    }

    /// What the user typed in a free-form value cell: JSON when it parses (numbers, true/false,
    /// objects, lists), else the text itself.
    static func parse(_ text: String) -> Any {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let data = trimmed.data(using: .utf8),
           let value = try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]),
           !(value is NSNull) {
            return value
        }
        return text
    }

    /// Dates as the agent writes them, shown short in the local time zone.
    static func shortDate(_ value: Any?, time: Bool = true) -> String {
        guard let date = ISODate.read(value) else { return value as? String ?? "" }
        return (time ? shortFormatter : dayFormatter).string(from: date)
    }

    private static let dayFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateStyle = .short
        f.timeStyle = .none
        f.doesRelativeDateFormatting = true
        return f
    }()

    private static let shortFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateStyle = .short
        f.timeStyle = .short
        f.doesRelativeDateFormatting = true
        return f
    }()
}
