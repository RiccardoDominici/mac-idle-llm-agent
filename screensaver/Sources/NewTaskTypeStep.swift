import AppKit

/// Step 1: what kind of task. One card per kind the user may add; one must be picked.
@MainActor
final class NewTaskTypeStep: NewTaskStepView {
    let view: NSView
    private let context: NewTaskStepContext
    private let status = UI.text(secondary: true)
    private let errorBar = MessageBar()
    private let grid = UI.column([], spacing: 8)
    private let detail = UI.text(secondary: true, small: true)
    private var cards: [TaskTypeCard] = []

    var firstResponder: NSView? { cards.first(where: \.isSelected) ?? cards.first }

    init(context: NewTaskStepContext) {
        self.context = context
        detail.maximumNumberOfLines = 3
        detail.preferredMaxLayoutWidth = NewTaskWizardChrome.pageWidth
        let stack = UI.column([errorBar, status, grid, detail, UI.spacer()], spacing: 12)
        UI.fillWidth(stack)
        view = stack
    }

    func load() {
        if let error = context.typesError {
            errorBar.show(error, style: .error, button: NewTaskText.retry) { [context] in context.reloadTypes() }
        } else {
            errorBar.hide()
        }
        status.stringValue = context.typesLoaded ? NewTaskText.noTypes : NewTaskText.loadingTypes
        status.isHidden = context.typesError != nil || !context.types.isEmpty
        if cards.map(\.type) != context.types { rebuild() }
        let selected = context.draft.type?.name
        cards.forEach { $0.isSelected = $0.type.name == selected }
        detail.stringValue = context.draft.type.map { $0.descriptionText } ?? ""
        detail.isHidden = context.draft.type == nil
    }

    /// Two cards per row, all of the same size.
    private func rebuild() {
        grid.arrangedSubviews.forEach { $0.removeFromSuperview() }
        cards = context.types.map { type in
            let card = TaskTypeCard(type: type)
            card.onPick = { [weak self] goOn in self?.pick(type, goOn: goOn) }
            card.onMove = { [weak self, weak card] step in
                guard let self, let card, let index = self.cards.firstIndex(of: card) else { return }
                let target = self.cards[min(max(index + step, 0), self.cards.count - 1)]
                target.window?.makeFirstResponder(target)
                self.pick(target.type, goOn: false)
            }
            return card
        }
        for start in stride(from: 0, to: cards.count, by: 2) {
            var pair: [NSView] = Array(cards[start..<min(start + 2, cards.count)])
            if pair.count == 1 { pair.append(NSView()) }
            let row = UI.row(pair, spacing: 8, alignment: .top)
            row.distribution = .fillEqually
            grid.addArrangedSubview(row)
        }
        UI.fillWidth(grid)
        grid.isHidden = cards.isEmpty
    }

    private func pick(_ type: TaskTypeInfo, goOn: Bool) {
        context.draft.type = type
        load()
        context.changed()
        if goOn { context.advance() }
    }
}
