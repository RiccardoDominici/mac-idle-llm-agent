import Foundation

/// What the New Task wizard has collected so far. Plain data: no views, no API.
final class NewTaskDraft {
    /// For a type whose folder is optional: where the task starts from.
    enum Start { case undecided, empty, copy }

    enum Priority: String, CaseIterable { case high, normal, low }

    var type: TaskTypeInfo?
    var start = Start.undecided
    /// As typed, chosen or dropped; kept when the user switches to "empty", so that switching back loses nothing.
    var folder = ""
    var instructions = ""
    var title = ""
    /// The user wrote the title: it is no longer replaced by the suggestion.
    var titleEdited = false
    var priority = Priority.normal

    /// Whether this task is given a folder at all.
    var usesFolder: Bool {
        switch type?.folder {
        case .required?: return true
        case .optional?: return start == .copy
        default: return false
        }
    }

    /// The folder `api add` receives: empty unless the task uses one.
    var folderToSend: String { usesFolder ? folder.trimmingCharacters(in: .whitespacesAndNewlines) : "" }

    /// The instructions without the `test_command: …` line of the "tests" type, which is a setting, not a request.
    var instructionsProse: String {
        guard type?.name == "tests" else { return instructions }
        return instructions.replacingOccurrences(of: #"(?mi)^\s*(?:test_command|comando_test)\s*:.*$"#, with: "",
                                                 options: .regularExpression)
    }

    /// A title made from what is known: the first words of the instructions for the types that start
    /// from a question or a request, else the type and the folder's name.
    var suggestedTitle: String {
        guard let type else { return "" }
        let firstLine = instructionsProse.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }.first { !$0.isEmpty } ?? ""
        let path = (folderToSend as NSString).expandingTildeInPath
        let folderName = folderToSend.isEmpty ? "" : (path as NSString).lastPathComponent
        if type.folder != .required, !firstLine.isEmpty { return Self.shortened(firstLine) }
        if !folderName.isEmpty { return NewTaskText.titleFor(type.labelText, folder: folderName) }
        return firstLine.isEmpty ? type.labelText : Self.shortened(firstLine)
    }

    /// The input of `api add`.
    var payload: JSONObject {
        ["title": title.trimmingCharacters(in: .whitespacesAndNewlines),
         "type": type?.name ?? "",
         "instructions": instructions.trimmingCharacters(in: .whitespacesAndNewlines),
         "folder": folderToSend,
         "priority": priority.rawValue]
    }

    /// At most `limit` characters, cut between words, without the punctuation left hanging.
    static func shortened(_ text: String, limit: Int = 60) -> String {
        let hanging = CharacterSet(charactersIn: ".,;:!?-–— ")
        guard text.count > limit else { return text.trimmingCharacters(in: hanging) }
        var cut = String(text.prefix(limit))
        if let space = cut.lastIndex(of: " "), cut.distance(from: cut.startIndex, to: space) > limit / 2 {
            cut = String(cut[..<space])
        }
        return cut.trimmingCharacters(in: hanging) + "…"
    }
}
