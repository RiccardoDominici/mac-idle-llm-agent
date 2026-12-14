import Foundation

/// One task type as `api types` describes it (docs/contract.md, `TaskTypeInfo`): what it does and what
/// must be asked for before `api add` can accept the task. An older agent does not send the newer keys
/// (`label`, `folder`, `folder_git`, `folder_file`, `instructions_*`): they are then worked out from the
/// keys it does send.
struct TaskTypeInfo: Equatable {
    enum FolderMode: String { case none, optional, required }

    var name: String
    var label: String
    var description: String
    var folder: FolderMode
    var folderHelp: String
    /// The folder must be inside a git repository.
    var folderGit: Bool
    /// One Markdown file will do in place of a folder.
    var folderFile: Bool
    /// 0: the instructions may be left empty.
    var instructionsMinWords: Int
    var instructionsHelp: String
    var instructionsExample: String
    var userCanAdd: Bool
    var output: String
    var finalState: String

    var instructionsRequired: Bool { instructionsMinWords > 0 }
    var needsReview: Bool { finalState.caseInsensitiveCompare("Needs review") == .orderedSame }

    // MARK: - What is shown

    // The agent writes its texts in English and the code reads some of them (`finalState`, `output`,
    // `folderHelp`): the stored properties stay as the agent sent them, these are their translations.
    var labelText: String { shown("label", label) }
    var descriptionText: String { shown("description", description) }
    var outputText: String { shown("output", output) }
    var folderHelpText: String { shown("folder_help", folderHelp) }
    var instructionsHelpText: String { shown("instructions_help", instructionsHelp) }
    var instructionsExampleText: String { shown("instructions_example", instructionsExample) }

    private func shown(_ field: String, _ english: String) -> String {
        Localization.agentText("type.\(name).\(field)", english)
    }

    /// The first sentence of the description as shown: what fits on a card. A sentence ends at ". " or
    /// ": " (closed with a full stop), or at the full stop of a language that writes no space after it.
    var summary: String {
        let text = descriptionText
        let ends = [". ", ": ", "。", "："].compactMap { text.range(of: $0)?.lowerBound }
        guard let end = ends.min() else { return text }
        return text[..<end] + (text[end...].hasPrefix(".") || text[end...].hasPrefix(":") ? "." : "。")
    }

    init(json: JSONObject) {
        name = json.string("name")
        label = json.optionalString("label") ?? Self.fallbackLabel(name)
        description = json.string("description")
        output = json.string("output")
        finalState = json.string("final_state")
        folderHelp = json.string("folder_help")
        userCanAdd = json["user_can_add"] == nil || json.bool("user_can_add")
        if let mode = json.optionalString("folder").flatMap(FolderMode.init(rawValue:)) {
            folder = mode
        } else if json.bool("folder_required") {
            folder = .required
        } else {
            // an older agent: "Optional: …" for the one type that may take a folder, "Not used." or nothing otherwise
            folder = folderHelp.lowercased().hasPrefix("optional") ? .optional : .none
        }
        folderGit = json["folder_git"] != nil ? json.bool("folder_git") : output == "a git branch"
        folderFile = json["folder_file"] != nil ? json.bool("folder_file") : name == "memory"
        instructionsMinWords = json.int("instructions_min_words") ?? Self.fallbackMinWords[name] ?? 0
        instructionsHelp = json.string("instructions_help")
        instructionsExample = json.string("instructions_example")
    }

    private static let fallbackMinWords = ["research": 3, "generic": 3, "tests": 1, "docs": 1]

    private static func fallbackLabel(_ name: String) -> String {
        let words = name.replacingOccurrences(of: "_", with: " ")
        return words.prefix(1).uppercased() + words.dropFirst()
    }
}
