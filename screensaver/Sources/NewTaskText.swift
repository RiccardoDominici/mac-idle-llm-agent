import Foundation

/// The texts of the New Task wizard.
enum NewTaskText {
    static var title: String { L("New Task") }
    static var menuItem: String { L("New Task…") }
    static var next: String { L("Next") }
    static var back: String { L("Back") }
    static var addTask: String { L("Add Task") }
    static var adding: String { L("Adding…") }
    static var edit: String { L("Edit") }
    static var choose: String { L("Choose…") }
    static var retry: String { L("Try Again") }
    static var added: String { L("Task added to the queue.") }

    static func position(_ number: Int, of total: Int) -> String { L("Step %1$ld of %2$ld", number, total) }

    // MARK: - Headings

    static func heading(_ step: NewTaskStep, draft: NewTaskDraft) -> String {
        switch step {
        case .type: return L("What kind of task is it?")
        case .folder:
            guard let type = draft.type else { return L("Which folder?") }
            if type.folder == .optional { return L("Where does it start from?") }
            return type.folderFile ? L("Which notes?") : (type.folderGit ? L("Which project?") : L("Which folder?"))
        case .instructions: return draft.type?.instructionsRequired == false ? L("Anything to add?") : L("What should the agent do?")
        case .details: return L("Name it and say how urgent it is")
        case .review: return L("Check and add")
        }
    }

    static func subtitle(_ step: NewTaskStep, draft: NewTaskDraft) -> String {
        switch step {
        case .type: return L("Pick one. The agent works on it while you are away from the Mac.")
        case .folder:
            guard let type = draft.type else { return "" }
            if type.folder == .optional { return L("The task gets a workspace of its own. Say what is in it at the start.") }
            return folderSubtitle(type)
        case .instructions:
            guard let type = draft.type else { return "" }
            return type.instructionsHelp.isEmpty ? L("Say what you want, in your own words.") : type.instructionsHelpText
        case .details: return L("The title is how the task appears in the queue. The priority decides its turn.")
        case .review: return L("This is what the agent will receive. Go back to change anything.")
        }
    }

    /// "This kind of task works on a git repository. It must already exist." The agent's English help
    /// ("A git repository.") is fitted into the sentence; a translated help is a sentence of its own,
    /// shown as it is: no language but English can be lowercased and embedded like that.
    private static func folderSubtitle(_ type: TaskTypeInfo) -> String {
        let translated = type.folderHelpText
        if translated != type.folderHelp { return L("%1$@ It must already exist.", translated) }
        let help = type.folderHelp.trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        let lowered = help.prefix(1).lowercased() + help.dropFirst()
        return L("This kind of task works on %1$@. It must already exist.", lowered)
    }

    // MARK: - Type

    static var loadingTypes: String { L("Asking the agent which tasks it can do…") }
    static var noTypes: String { L("The agent did not list any task type.") }
    static var pickType: String { L("Pick a kind of task to continue.") }
    static func youGet(_ output: String) -> String { L("You get: %1$@", output) }
    static var reviewed: String { L("You review it") }
    static var notReviewed: String { L("Done on its own") }

    // MARK: - Folder

    static var startEmpty: String { L("Start from an empty folder") }
    static var startEmptyNote: String { L("The agent creates everything from scratch in its own workspace.") }
    static var startCopy: String { L("Start from a copy of a project") }
    static var startCopyNote: String { L("The folder you choose is copied into the workspace. The original is never modified.") }
    static var pickStart: String { L("Choose how the task starts: from an empty folder or from a copy of a project.") }
    static var folderPlaceholder: String { L("~/path/to/folder") }
    static var dropFolder: String { L("…or drop a folder here") }
    static var dropFolderOrFile: String { L("…or drop a folder or a Markdown file here") }
    static var folderMissing: String { L("Choose the folder: type its path, click Choose… or drop it here.") }
    static var folderOrFileMissing: String { L("Choose the folder or the Markdown file: type its path, click Choose… or drop it here.") }
    static var pathNotFound: String { L("Nothing exists at this path. Check it, or use Choose…") }
    static var fileNotFolder: String { L("This is a file. A folder is needed.") }
    static var fileNotMarkdown: String { L("This file is not Markdown. Choose a .md file or a folder.") }
    static var notGit: String { L("This folder is not in a git repository. This kind of task works on a branch, so it needs one.") }
    static var folderSeeAbove: String { L("This path cannot be used: see why under it.") }
    static func folderFound(_ type: TaskTypeInfo, isFile: Bool) -> String {
        if isFile { return L("Markdown file found.") }
        return type.folderGit ? L("Folder found, in a git repository.") : L("Folder found.")
    }

    // MARK: - Instructions

    static var example: String { L("Example:") }
    static var useExample: String { L("Start From the Example") }
    static func instructionsNote(required: Bool) -> String {
        required ? L("⌘Return continues.") : L("Optional. Leave it empty if there is nothing to add. ⌘Return continues.")
    }
    static func instructionsMissing(_ type: TaskTypeInfo) -> String {
        switch type.name {
        case "research": return L("Write the question the agent must answer.")
        case "generic": return L("Write what the agent must build.")
        case "tests": return L("Say which module needs tests (a test_command: line alone is not enough).")
        case "docs": return L("Say which module or folder to document.")
        default: return L("Write the instructions for the agent.")
        }
    }
    static func instructionsTooShort(words: Int) -> String {
        L("That is too short to work from: write at least %1$ld words.", words)
    }
    static var adviceHowToTest: String { L("Tip: say how the result must be tested, and when it counts as finished.") }

    // MARK: - Title and priority

    static var titleLabel: String { L("Title") }
    static var titlePlaceholder: String { L("A short name for the task") }
    static var titleNote: String { L("Suggested from what you entered. Change it as you like.") }
    static var titleMissing: String { L("Give the task a title.") }
    static var priorityLabel: String { L("Priority") }
    static func priorityName(_ priority: NewTaskDraft.Priority) -> String {
        switch priority {
        case .high: return L("High")
        case .normal: return L("Normal")
        case .low: return L("Low")
        }
    }
    static func priorityNote(_ priority: NewTaskDraft.Priority) -> String {
        switch priority {
        case .high: return L("Runs before the other tasks in the queue.")
        case .normal: return L("Runs in order of arrival, after the high-priority tasks.")
        case .low: return L("Runs after all your other tasks.")
        }
    }

    // MARK: - Review

    static var reviewIncomplete: String { L("Something is still missing on an earlier step.") }
    static var rowType: String { L("Kind") }
    static var rowFolder: String { L("Folder") }
    static var rowInstructions: String { L("Instructions") }
    static var rowTitle: String { L("Title") }
    static var rowPriority: String { L("Priority") }
    static func editRow(_ caption: String) -> String { L("Edit %1$@", caption) }
    static var rowOutcome: String { L("Then") }
    static var noInstructions: String { L("None") }
    static func moreLines(_ count: Int) -> String {
        count == 1 ? L("… (1 more line)") : L("… (%1$ld more lines)", count)
    }
    static var emptyWorkspace: String { L("An empty workspace") }
    static func copyOf(_ folder: String) -> String { L("A copy of %1$@", folder) }
    static func outcome(_ type: TaskTypeInfo) -> String {
        if type.output.isEmpty {
            return type.needsReview
                ? L("It joins the queue and runs while the Mac is idle. You get the result; then it waits for your review in the Queue.")
                : L("It joins the queue and runs while the Mac is idle. You get the result; then it is done, with nothing to review.")
        }
        return type.needsReview
            ? L("It joins the queue and runs while the Mac is idle. You get %1$@; then it waits for your review in the Queue.", type.outputText)
            : L("It joins the queue and runs while the Mac is idle. You get %1$@; then it is done, with nothing to review.", type.outputText)
    }
    /// The suggested title of a task that has only a kind and a folder: "Write missing tests: src".
    static func titleFor(_ label: String, folder: String) -> String { L("%1$@: %2$@", label, folder) }
    static func goTo(_ step: NewTaskStep) -> String {
        switch step {
        case .type: return L("Change the Kind")
        case .folder: return L("Fix the Folder")
        case .instructions: return L("Fix the Instructions")
        case .details: return L("Fix the Title")
        case .review: return ""
        }
    }
}
