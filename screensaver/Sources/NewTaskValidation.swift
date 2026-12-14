import Foundation

/// The pages of the New Task wizard, in order.
enum NewTaskStep: Int, CaseIterable {
    case type, folder, instructions, details, review
}

/// What the wizard needs to know about a path. The real one looks at the disk; previews use a stand-in.
struct FolderProbe {
    enum Kind { case missing, file, folder }

    var kind: (String) -> Kind
    /// The path is inside a git repository: it, or a folder above it, holds `.git`
    /// (the agent asks git the same question when the task starts).
    var insideGit: (String) -> Bool

    static let disk = FolderProbe(
        kind: { path in
            var isDirectory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: expanded(path), isDirectory: &isDirectory) else { return .missing }
            return isDirectory.boolValue ? .folder : .file
        },
        insideGit: { path in
            var url = URL(fileURLWithPath: expanded(path)).standardizedFileURL
            while true {
                if FileManager.default.fileExists(atPath: url.appendingPathComponent(".git").path) { return true }
                let parent = url.deletingLastPathComponent()
                if parent.path == url.path { return false }
                url = parent
            }
        })

    static func expanded(_ path: String) -> String {
        (path.trimmingCharacters(in: .whitespacesAndNewlines) as NSString).expandingTildeInPath
    }
}

/// What is still missing on each page. Pure: the same answers drive the Next button, the hint beside
/// it and the self-test.
enum NewTaskValidation {
    /// Fewer words than this are not instructions, even where the agent would accept one.
    static let sensibleMinWords = 3

    /// The folder page is left out for a type that uses no folder.
    static func steps(for type: TaskTypeInfo?) -> [NewTaskStep] {
        NewTaskStep.allCases.filter { $0 != .folder || type == nil || type?.folder != TaskTypeInfo.FolderMode.none }
    }

    /// nil when the page is complete; else what to do, as a sentence for the user.
    static func problem(in step: NewTaskStep, draft: NewTaskDraft, probe: FolderProbe = .disk) -> String? {
        guard let type = draft.type else { return NewTaskText.pickType }
        switch step {
        case .type: return nil
        case .folder: return folderStepProblem(draft: draft, type: type, probe: probe)
        case .instructions: return instructionsProblem(draft: draft, type: type)
        case .details:
            return draft.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? NewTaskText.titleMissing : nil
        case .review:
            return firstIncomplete(draft: draft, probe: probe).map { _ in NewTaskText.reviewIncomplete }
        }
    }

    /// The first page before the review that still misses something.
    static func firstIncomplete(draft: NewTaskDraft, probe: FolderProbe = .disk) -> NewTaskStep? {
        steps(for: draft.type).first { $0 != .review && problem(in: $0, draft: draft, probe: probe) != nil }
    }

    private static func folderStepProblem(draft: NewTaskDraft, type: TaskTypeInfo, probe: FolderProbe) -> String? {
        switch type.folder {
        case .none: return nil
        case .optional:
            switch draft.start {
            case .undecided: return NewTaskText.pickStart
            case .empty: return nil
            case .copy: return folderProblem(path: draft.folder, type: type, probe: probe)
            }
        case .required: return folderProblem(path: draft.folder, type: type, probe: probe)
        }
    }

    /// What is wrong with a path for this type; nil when the task could start from it.
    static func folderProblem(path: String, type: TaskTypeInfo, probe: FolderProbe = .disk) -> String? {
        let path = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !path.isEmpty else { return type.folderFile ? NewTaskText.folderOrFileMissing : NewTaskText.folderMissing }
        switch probe.kind(path) {
        case .missing: return NewTaskText.pathNotFound
        case .file:
            guard type.folderFile else { return NewTaskText.fileNotFolder }
            guard (path as NSString).pathExtension.lowercased() == "md" else { return NewTaskText.fileNotMarkdown }
        case .folder: break
        }
        if type.folderGit, !probe.insideGit(path) { return NewTaskText.notGit }
        return nil
    }

    private static func instructionsProblem(draft: NewTaskDraft, type: TaskTypeInfo) -> String? {
        guard type.instructionsRequired else { return nil }
        let count = words(draft.instructionsProse)
        if count == 0 { return NewTaskText.instructionsMissing(type) }
        let needed = max(type.instructionsMinWords, sensibleMinWords)
        return count < needed ? NewTaskText.instructionsTooShort(words: needed) : nil
    }

    /// Advice that does not stop the user: the instructions are valid, but something would make them better.
    static func advice(in step: NewTaskStep, draft: NewTaskDraft) -> String? {
        guard step == .instructions, let type = draft.type, type.folder == .optional else { return nil }
        guard words(draft.instructionsProse) > 0 else { return nil }
        let text = draft.instructions.lowercased()
        return ["test", "verif", "check"].contains { text.contains($0) } ? nil : NewTaskText.adviceHowToTest
    }

    /// Words as the agent counts them: runs of letters and digits.
    static func words(_ text: String) -> Int {
        text.split(whereSeparator: { !($0.isLetter || $0.isNumber) }).count
    }
}
