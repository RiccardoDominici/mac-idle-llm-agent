import AppKit

/// One page of the wizard. Pages read and write the draft through the context and never talk to each other.
@MainActor
protocol NewTaskStepView: AnyObject {
    var view: NSView { get }
    /// Copies the draft into the controls: the page is about to be shown, or the draft changed elsewhere.
    func load()
    /// What gets the keyboard when the page appears.
    var firstResponder: NSView? { get }
}

/// What the pages share with the wizard.
@MainActor
final class NewTaskStepContext {
    let draft = NewTaskDraft()
    var types: [TaskTypeInfo] = []
    var typesLoaded = false
    var typesError: String?
    var submitError: ApiFailure?
    var probe = FolderProbe.disk
    /// A page changed the draft: the wizard checks the page again.
    var changed: () -> Void = {}
    /// A page asks to go on (double-click on a type).
    var advance: () -> Void = {}
    var jump: (NewTaskStep) -> Void = { _ in }
    /// A page asks to close the wizard (Esc where a text view would keep the key for itself).
    var cancel: () -> Void = {}
    var reloadTypes: () -> Void = {}
}

/// "New Task…", step by step: the kind of task, the folder when the kind uses one, the instructions,
/// title and priority, then a summary and Add Task. Next stays off until the page is complete, and
/// the line beside it says what is missing. Types come from `api types`, the task goes to `api add`.
///
/// Shown as a sheet with `begin(on:)`. Everything a click does is also a method (`edit`, `advance`,
/// `back`, `go(to:)`), so the self-test and the previews drive the same code without a window.
@MainActor
final class NewTaskWizard: NSObject {
    let context = NewTaskStepContext()
    private(set) var step = NewTaskStep.type
    private(set) var createdID: String?
    private(set) var isSubmitting = false
    private(set) var isFinished = false
    /// Called once, with the new task's id or nil when cancelled.
    var onFinish: (String?) -> Void = { _ in }

    private let api: ApiClient
    private let initialType: String?
    private lazy var chrome = NewTaskWizardChrome(target: self, cancel: #selector(cancelAction),
                                                  back: #selector(backAction), next: #selector(nextAction))
    private var pages: [NewTaskStep: NewTaskStepView] = [:]
    private var sheet: NSWindow?

    var draft: NewTaskDraft { context.draft }
    var content: NewTaskWizardView { chrome.root }
    var steps: [NewTaskStep] { NewTaskValidation.steps(for: draft.type) }
    /// What the current page still misses; nil when Next may be pressed.
    var problem: String? { NewTaskValidation.problem(in: step, draft: draft, probe: context.probe) }
    var canAdvance: Bool { problem == nil && !isSubmitting && !isFinished }
    var windowNumber: Int { sheet?.windowNumber ?? 0 }

    /// `initialType`: the kind already selected when the wizard opens (launch flag).
    init(api: ApiClient, initialType: String? = nil) {
        self.api = api
        self.initialType = initialType
        super.init()
        context.changed = { [weak self] in self?.refresh() }
        context.advance = { [weak self] in self?.advance() }
        context.jump = { [weak self] step in self?.go(to: step) }
        context.reloadTypes = { [weak self] in self?.loadTypes() }
        context.cancel = { [weak self] in self?.cancel() }
        chrome.root.onCommandReturn = { [weak self] in self?.advance() }
        show(step)
    }

    /// `completion(id)`: the new task's id, or nil when cancelled.
    func begin(on parent: NSWindow, completion: @escaping @MainActor (String?) -> Void) {
        let sheet = NSWindow(contentRect: NSRect(origin: .zero, size: NewTaskWizardChrome.size),
                             styleMask: [.titled], backing: .buffered, defer: false)
        sheet.isReleasedWhenClosed = false
        sheet.contentView = content
        self.sheet = sheet
        onFinish = { [weak parent] id in
            parent?.endSheet(sheet, returnCode: id == nil ? .cancel : .OK)
            completion(id)
        }
        parent.beginSheet(sheet)
        focus()
        Log.write("new-task wizard \(sheet.windowNumber) shown")
        loadTypes()
    }

    // MARK: - Types

    func loadTypes() {
        context.typesError = nil
        reloadPage()
        api.call("types") { [weak self] result in
            guard let self, !self.isFinished else { return }
            switch result {
            case .success(let answer): self.load(types: answer.objects("types").map(TaskTypeInfo.init(json:)))
            case .failure(let failure):
                self.context.typesError = failure.message
                self.reloadPage()
            }
        }
    }

    /// Kinds only the agent creates (self_improvement) are not offered.
    func load(types: [TaskTypeInfo]) {
        context.types = types.filter(\.userCanAdd)
        context.typesLoaded = true
        if let name = draft.type?.name ?? initialType {
            draft.type = context.types.first { $0.name == name }
        }
        reloadPage()
    }

    // MARK: - Moving

    /// Changes the draft as a click or a keystroke would, then redraws and checks the page.
    func edit(_ change: (NewTaskDraft) -> Void) {
        change(draft)
        reloadPage()
    }

    /// Next, or Add Task on the last page. False when the page is not complete: nothing happens.
    @discardableResult
    func advance() -> Bool {
        guard canAdvance else { return false }
        if step == .review {
            submit()
        } else if let index = steps.firstIndex(of: step), index + 1 < steps.count {
            show(steps[index + 1])
        }
        return true
    }

    func back() {
        guard !isSubmitting, let index = steps.firstIndex(of: step), index > 0 else { return }
        show(steps[index - 1])
    }

    /// Jumps to a page that is already reachable: every page before it must be complete.
    func go(to target: NewTaskStep) {
        guard !isSubmitting, steps.contains(target) else { return }
        let blocked = steps.prefix { $0 != target }
            .contains { NewTaskValidation.problem(in: $0, draft: draft, probe: context.probe) != nil }
        if !blocked { show(target) }
    }

    func cancel() {
        guard !isSubmitting else { return }
        finish(nil)
    }

    private func show(_ target: NewTaskStep) {
        step = target
        // the suggestion follows the other pages until the user writes a title of their own
        if target == .details, !draft.titleEdited { draft.title = draft.suggestedTitle }
        if target != .review { context.submitError = nil }
        let page = page(for: target)
        chrome.show(page: page.view)
        reloadPage()
        focus()
    }

    private func page(for step: NewTaskStep) -> NewTaskStepView {
        if let page = pages[step] { return page }
        let page: NewTaskStepView
        switch step {
        case .type: page = NewTaskTypeStep(context: context)
        case .folder: page = NewTaskFolderStep(context: context)
        case .instructions: page = NewTaskInstructionsStep(context: context)
        case .details: page = NewTaskDetailsStep(context: context)
        case .review: page = NewTaskReviewStep(context: context)
        }
        pages[step] = page
        return page
    }

    private func reloadPage() {
        pages[step]?.load()
        refresh()
    }

    private func focus() {
        guard let sheet, let view = pages[step]?.firstResponder else { return }
        sheet.makeFirstResponder(view)
    }

    /// The header, the buttons and the hint, from the draft as it is now.
    private func refresh() {
        let all = steps
        chrome.show(index: all.firstIndex(of: step) ?? 0, total: all.count,
                    heading: NewTaskText.heading(step, draft: draft), subtitle: NewTaskText.subtitle(step, draft: draft))
        chrome.backButton.isEnabled = step != all.first && !isSubmitting
        chrome.cancelButton.isEnabled = !isSubmitting
        chrome.nextButton.title = step == .review ? (isSubmitting ? NewTaskText.adding : NewTaskText.addTask) : NewTaskText.next
        chrome.nextButton.isEnabled = canAdvance
        if step == .type, !context.typesLoaded {
            chrome.showHint(nil, warning: false)     // the page itself says it is loading, or why it could not
        } else if let problem {
            // a path that cannot be used has its reason right under it: the hint only points there
            let pathShown = step == .folder && !draft.folder.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                && (draft.type?.folder == .required || draft.start == .copy)
            chrome.showHint(pathShown ? NewTaskText.folderSeeAbove : problem, warning: true)
        } else {
            chrome.showHint(NewTaskValidation.advice(in: step, draft: draft), warning: false)
        }
    }

    // MARK: - Adding

    private func submit() {
        isSubmitting = true
        context.submitError = nil
        reloadPage()
        api.call("add", input: draft.payload) { [weak self] result in
            guard let self else { return }
            self.isSubmitting = false
            switch result {
            case .success(let answer): self.finish(answer.string("id"))
            case .failure(let failure): self.show(submitFailure: failure)
            }
        }
    }

    /// The agent refused the task: the reason stays on the summary page, with a way to the page at fault.
    func show(submitFailure failure: ApiFailure) {
        context.submitError = failure
        reloadPage()
    }

    private func finish(_ id: String?) {
        guard !isFinished else { return }
        isFinished = true
        createdID = id
        onFinish(id)
    }

    @objc private func cancelAction() { cancel() }
    @objc private func backAction() { back() }
    @objc private func nextAction() { advance() }
}
